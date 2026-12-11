// FedFleet gateway (WBS 12.1, minimal): the public way into the control API.
// 1. Only allow-listed routes pass. 2. The caller must send `Authorization: Bearer <API_TOKEN>`.
// 3. A per-caller rate limit applies. 4. The request goes to the control API on the Oracle VM
//    through a Workers VPC Service (a Cloudflare Tunnel from the VM; no public address, no
//    inbound port), with the origin key the API checks.
// Sign-in: with TEAM_DOMAIN and POLICY_AUD set (Cloudflare Access enabled on this Worker), the
// caller's identity is the Access JWT's, checked in src/access.js; the shared API_TOKEN is then
// refused unless ALLOW_API_TOKEN is "1" (for the switch-over). Without them, API_TOKEN as before.
// The identity goes to the control API as X-FedFleet-User, which decides roles.
// Secrets (wrangler secret put): API_TOKEN, ORIGIN_KEY. Bindings (wrangler.toml): CONTROL_API,
// LIMITER (writes: POST, 10 a minute) and READ_LIMITER (reads: GET, 120 a minute, enough for the
// console polling every few seconds).
// The console (deploy/console, built to deploy/console/dist) is served from this Worker's static
// assets under /console/, on the same address as the API, so its calls carry the Access sign-in.

import { identityOf, verifyAccessJwt } from "./access.js";

const ROUTES = [
  ["GET", /^\/whoami$/],
  ["GET", /^\/healthz$/],
  ["GET", /^\/status$/],
  ["GET", /^\/runs$/],
  ["GET", /^\/runs\/[a-z0-9][a-z0-9.\-/]{0,80}$/],
  ["POST", /^\/runs$/],
  ["POST", /^\/runs\/[a-z0-9][a-z0-9-]{0,39}\/stop$/],
  ["GET", /^\/tasks$/],
  ["GET", /^\/sites$/],
  ["GET", /^\/overview$/],
  ["GET", /^\/estimate$/],
  ["POST", /^\/operations\/site2$/],
  ["GET", /^\/specs$/],
  ["GET", /^\/specs\/[0-9a-f]{64}$/],
  ["POST", /^\/specs$/],
  ["POST", /^\/specs\/[0-9a-f]{64}\/(approve|reject)$/],
  ["GET", /^\/joins$/],
  ["POST", /^\/joins$/],
  ["POST", /^\/joins\/[0-9a-f]{16}\/(approve|reject)$/],
  ["POST", /^\/sites\/[a-z0-9][a-z0-9-]{1,30}\/remove$/],
  ["GET", /^\/metrics\/[a-z0-9][a-z0-9.\-/]{0,80}$/],
  ["GET", /^\/alerts$/],
  ["GET", /^\/audit$/],
];
// Largest request body per route: a model description can list up to 32 layers and 100 classes.
const BODY_LIMIT = { "/specs": 12000 };
// The only route that takes a query string; anything else is dropped before forwarding.
const QUERY_ROUTES = new Set(["/estimate"]);
const QUERY_OK = /^\?[A-Za-z0-9_=&.\-]{0,300}$/;
const ORIGIN = "http://127.0.0.1:8088";

function json(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

// The console's own files: scripts, styles and fonts from this address only; inline style
// attributes are allowed because the charts set them. No framing.
const CONSOLE_HEADERS = {
  "content-security-policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
  "x-content-type-options": "nosniff",
  "referrer-policy": "same-origin",
};

async function consoleFile(request, env, url) {
  if (!env.ASSETS) return json(404, { error: "console not deployed: build deploy/console before wrangler deploy" });
  const path = url.pathname.slice("/console".length) || "/";
  const res = await env.ASSETS.fetch(new Request(new URL(path, url.origin), { method: "GET", headers: request.headers }));
  const out = new Response(res.body, res);
  for (const [k, v] of Object.entries(CONSOLE_HEADERS)) out.headers.set(k, v);
  // index.html must be re-read after every deploy; the hashed files under assets/ never change.
  out.headers.set("cache-control", path.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "no-cache");
  return out;
}

function sameToken(a, b) {
  const enc = new TextEncoder();
  const x = enc.encode(a), y = enc.encode(b);
  if (x.length !== y.length) return false;
  let d = 0;
  for (let i = 0; i < x.length; i++) d |= x[i] ^ y[i];
  return d === 0;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/" && request.method === "GET") {
      // A person opening the address gets the console; scripts asking for JSON get the route list.
      if ((request.headers.get("accept") || "").includes("text/html")) return Response.redirect(`${url.origin}/console/`, 302);
      return json(200, { service: "FedFleet gateway", console: "/console/", routes: ROUTES.map(([m, r]) => `${m} ${r.source}`) });
    }
    if (url.pathname === "/console" && request.method === "GET") return Response.redirect(`${url.origin}/console/`, 301);
    if (url.pathname.startsWith("/console/") && !url.pathname.includes("..")) {
      if (request.method !== "GET" && request.method !== "HEAD") return json(405, { error: "the console is read-only" });
      return consoleFile(request, env, url);
    }
    if (url.pathname.includes("..") || !ROUTES.some(([m, r]) => m === request.method && r.test(url.pathname))) {
      return json(404, { error: "no such route" });
    }
    if (!env.ORIGIN_KEY) return json(503, { error: "gateway secrets not set" });
    const access = Boolean(env.TEAM_DOMAIN && env.POLICY_AUD);
    let user = null, tokenId = null;
    const jwt = request.headers.get("cf-access-jwt-assertion");
    if (access && jwt) {
      try {
        user = identityOf(await verifyAccessJwt(jwt, env));
      } catch (e) {
        return json(401, { error: `sign-in not accepted: ${e.message}` });
      }
      if (!user) return json(401, { error: "sign-in carries no identity" });
    } else {
      const auth = request.headers.get("authorization") || "";
      const token = auth.startsWith("Bearer ") ? auth.slice(7) : "";
      const tokenAllowed = env.API_TOKEN && (!access || env.ALLOW_API_TOKEN === "1");
      if (!tokenAllowed || !token || !sameToken(token, env.API_TOKEN)) {
        return json(401, { error: access ? "sign in through Cloudflare Access" : "missing or wrong token" });
      }
      // Who is calling, for the audit log: a short fingerprint of the token, never the token.
      const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token)));
      tokenId = Array.from(digest.slice(0, 6), (b) => b.toString(16).padStart(2, "0")).join("");
      user = `token:${tokenId}`;
    }

    const limiter = request.method === "GET" ? (env.READ_LIMITER || env.LIMITER) : env.LIMITER;
    if (limiter) {
      // Per signed-in person (or token); per address only as a last resort.
      const key = user || request.headers.get("cf-connecting-ip") || "unknown";
      const { success } = await limiter.limit({ key: `${key}:${request.method}` });
      if (!success) return json(429, { error: "rate limit exceeded, try again in a minute" });
    }
    let search = "";
    if (QUERY_ROUTES.has(url.pathname) && url.search) {
      if (!QUERY_OK.test(url.search)) return json(400, { error: "bad query string" });
      search = url.search;
    }

    // Who is calling, for the control API's roles and audit log: the identity above, and the
    // caller's address and client as Cloudflare saw them. Caller-supplied X-FedFleet-* headers are
    // never passed on: these are built fresh.
    const headers = new Headers({
      "x-fedfleet-user": user,
      "x-fedfleet-origin-key": env.ORIGIN_KEY,
      "x-fedfleet-client-ip": request.headers.get("cf-connecting-ip") || "unknown",
      "x-fedfleet-client-agent": (request.headers.get("user-agent") || "").slice(0, 200),
    });
    if (tokenId) headers.set("x-fedfleet-token-id", tokenId);
    let body;
    if (request.method === "POST") {
      headers.set("content-type", "application/json");
      body = await request.text();
      if (body.length > (BODY_LIMIT[url.pathname] || 2000)) return json(413, { error: "body too large" });
    }
    try {
      const upstream = await env.CONTROL_API.fetch(ORIGIN + url.pathname + search, { method: request.method, headers, body });
      return new Response(upstream.body, {
        status: upstream.status,
        headers: { "content-type": upstream.headers.get("content-type") || "application/json", "cache-control": "no-store" },
      });
    } catch (e) {
      return json(502, { error: "control API unreachable through the tunnel" });
    }
  },
};
