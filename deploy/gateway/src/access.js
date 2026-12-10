// Cloudflare Access sign-in for the FedFleet gateway: who is calling, proven by Cloudflare.
//
// With Access enabled on this Worker, Cloudflare signs every request that passed its login with
// a JWT in the Cf-Access-Jwt-Assertion header. Cloudflare's docs say the Worker must still check
// it, so a request that reached the Worker some other way cannot claim an identity. This checks
// it with Web Crypto only (no npm dependency): RS256 signature against the team's published keys
// (<TEAM_DOMAIN>/cdn-cgi/access/certs, cached for an hour), issuer = TEAM_DOMAIN, audience
// includes POLICY_AUD (the Access application's AUD tag), and the time window (exp, nbf).
//
// Identity: a person signs in with their email; a script uses an Access service token, whose JWT
// carries the token's client id as common_name instead (inferred from Cloudflare's service-token
// design; checked when the first service token is used).

const enc = new TextEncoder();
const CACHE_MS = 3600 * 1000;
let keyCache = { url: "", at: 0, keys: [] };

function b64urlToBytes(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const bin = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

function decodePart(s) {
  return JSON.parse(new TextDecoder().decode(b64urlToBytes(s)));
}

async function teamKeys(teamDomain, fetchImpl, now) {
  const url = `${teamDomain}/cdn-cgi/access/certs`;
  if (keyCache.url === url && now - keyCache.at < CACHE_MS && keyCache.keys.length) return keyCache.keys;
  const res = await fetchImpl(url);
  if (!res.ok) throw new Error(`could not fetch Access keys (${res.status})`);
  const body = await res.json();
  keyCache = { url, at: now, keys: Array.isArray(body.keys) ? body.keys : [] };
  return keyCache.keys;
}

export function resetKeyCache() {
  keyCache = { url: "", at: 0, keys: [] };
}

// Returns the verified payload, or throws an Error saying why the token is not accepted.
export async function verifyAccessJwt(token, env, fetchImpl = fetch, nowMs = Date.now()) {
  const parts = String(token || "").split(".");
  if (parts.length !== 3) throw new Error("malformed token");
  let header, payload;
  try {
    header = decodePart(parts[0]);
    payload = decodePart(parts[1]);
  } catch {
    throw new Error("malformed token");
  }
  if (header.alg !== "RS256") throw new Error("unexpected algorithm");
  const team = String(env.TEAM_DOMAIN || "").replace(/\/+$/, "");
  const jwk = (await teamKeys(team, fetchImpl, nowMs)).find((k) => k.kid === header.kid);
  if (!jwk) throw new Error("unknown signing key");
  const key = await crypto.subtle.importKey("jwk", { kty: jwk.kty, n: jwk.n, e: jwk.e, alg: "RS256", ext: true },
    { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const ok = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64urlToBytes(parts[2]),
    enc.encode(`${parts[0]}.${parts[1]}`));
  if (!ok) throw new Error("bad signature");
  const now = Math.floor(nowMs / 1000);
  if (typeof payload.exp !== "number" || payload.exp < now - 30) throw new Error("token expired");
  if (typeof payload.nbf === "number" && payload.nbf > now + 30) throw new Error("token not yet valid");
  if (payload.iss !== team) throw new Error("wrong issuer");
  const aud = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (!aud.includes(env.POLICY_AUD)) throw new Error("wrong audience");
  return payload;
}

// The caller's identity from a verified payload: "<email>" for a person, "service:<id>" for a
// script with an Access service token.
export function identityOf(payload) {
  if (typeof payload.email === "string" && payload.email.includes("@")) return payload.email.toLowerCase();
  if (typeof payload.common_name === "string" && payload.common_name) return `service:${payload.common_name}`;
  return null;
}
