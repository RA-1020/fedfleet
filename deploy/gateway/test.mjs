// node deploy/gateway/test.mjs — checks the gateway with a fake VPC binding and limiter.
import assert from "node:assert/strict";
import worker from "./src/index.js";

const calls = [];
let allow = true;
const env = {
  API_TOKEN: "user-token", ORIGIN_KEY: "origin-key",
  CONTROL_API: { fetch: async (u, init) => { calls.push({ u, init }); return new Response('{"ok":1}', { status: 200, headers: { "content-type": "application/json" } }); } },
  LIMITER: { limit: async () => ({ success: allow }) },
};
const req = (path, opts = {}) => worker.fetch(new Request("https://gw.example" + path, opts), env);
const auth = { authorization: "Bearer user-token" };
let r0;

assert.equal((await req("/")).status, 200);
r0 = await req("/", { headers: { accept: "text/html,application/xhtml+xml" } });
assert.equal(r0.status, 302);
assert.equal(r0.headers.get("location"), "https://gw.example/console/");
assert.equal((await req("/admin", { headers: auth })).status, 404);
assert.equal((await req("/runs", { method: "DELETE", headers: auth })).status, 404);
assert.equal((await req("/status")).status, 401);
assert.equal((await req("/status", { headers: { authorization: "Bearer nope" } })).status, 401);
assert.equal(calls.length, 0, "nothing forwarded without a valid token");

let r = await req("/status", { headers: auth });
assert.equal(r.status, 200);
assert.equal(calls[0].u, "http://127.0.0.1:8088/status");
assert.equal(calls[0].init.headers.get("x-fedfleet-origin-key"), "origin-key");
assert.equal(calls[0].init.headers.get("authorization"), null, "user token not passed upstream");
assert.match(calls[0].init.headers.get("x-fedfleet-token-id"), /^[0-9a-f]{12}$/, "token fingerprint for the audit log");
assert.ok(!calls[0].init.headers.get("x-fedfleet-token-id").includes("tok"), "fingerprint, not the token");
assert.ok(calls[0].init.headers.get("x-fedfleet-client-ip"), "caller address for the audit log");

r = await req("/runs", { method: "POST", headers: { ...auth, "content-type": "application/json" }, body: '{"name":"demo","rounds":2}' });
assert.equal(r.status, 200);
assert.equal(calls[1].init.body, '{"name":"demo","rounds":2}');
assert.equal((await req("/runs", { method: "POST", headers: auth, body: "x".repeat(3000) })).status, 413);
assert.equal((await req("/runs/fedfleet-runs-e9/full-lr0.0005", { headers: auth })).status, 200);

assert.equal((await req("/runs/a/../../etc", { headers: auth })).status, 404);
allow = false;
assert.equal((await req("/status", { headers: auth })).status, 429);
allow = true;
env.CONTROL_API.fetch = async () => { throw new Error("tunnel down"); };
assert.equal((await req("/status", { headers: auth })).status, 502);
// v2 routes
env.CONTROL_API.fetch = async (u, init) => { calls.push({ u, init }); return new Response("{}", { status: 202 }); };
const n = calls.length;
for (const p of ["/tasks", "/sites", "/overview", "/estimate"]) assert.equal((await req(p, { headers: auth })).status, 202, p);
assert.equal((await req("/runs/demo-1/stop", { method: "POST", headers: auth })).status, 202);
assert.equal((await req("/operations/site2", { method: "POST", headers: auth, body: '{"action":"start","confirm":"site2"}' })).status, 202);
await req("/runs/demo-1/stop", { headers: auth });   // a GET is only a run lookup (the API answers 404)
assert.equal(calls.at(-1).init.method, "GET", "a GET never becomes a stop");
assert.equal((await req("/runs/a/b/stop", { method: "POST", headers: auth })).status, 404);
assert.equal((await req("/operations/site1", { method: "POST", headers: auth })).status, 404);
await req("/estimate?task=cifar10-cnn&rounds=5", { headers: auth });
assert.equal(calls.at(-1).u, "http://127.0.0.1:8088/estimate?task=cifar10-cnn&rounds=5");
await req("/overview?x=1", { headers: auth });
assert.equal(calls.at(-1).u, "http://127.0.0.1:8088/overview", "query dropped on other routes");
assert.equal((await req("/estimate?task=%3Cscript%3E", { headers: auth })).status, 400);
assert.equal(calls.length, n + 9);
// model descriptions
const H = "a".repeat(64);
for (const [m, p] of [["GET", "/specs"], ["GET", `/specs/${H}`], ["POST", `/specs/${H}/approve`], ["POST", `/specs/${H}/reject`]])
  assert.equal((await req(p, { method: m, headers: auth })).status, 202, `${m} ${p}`);
assert.equal((await req("/specs", { method: "POST", headers: auth, body: "x".repeat(5000) })).status, 202, "descriptions may be larger");
assert.equal((await req("/specs", { method: "POST", headers: auth, body: "x".repeat(13000) })).status, 413);
assert.equal((await req("/runs", { method: "POST", headers: auth, body: "x".repeat(5000) })).status, 413, "other routes keep 2000");
assert.equal((await req(`/specs/${H}/delete`, { method: "POST", headers: auth })).status, 404);
assert.equal((await req("/specs/ABC", { headers: auth })).status, 404);
// joins
for (const [m, p] of [["GET", "/joins"], ["POST", "/joins"], ["POST", "/joins/aaaaaaaaaaaaaaaa/approve"],
                      ["POST", "/joins/aaaaaaaaaaaaaaaa/reject"], ["POST", "/sites/hospital-a/remove"]])
  assert.equal((await req(p, { method: m, headers: auth, body: m === "POST" ? "{}" : undefined })).status, 202, `${m} ${p}`);
assert.equal((await req("/joins/xyz/approve", { method: "POST", headers: auth })).status, 404);
assert.equal((await req("/sites/hospital-a/remove", { headers: auth })).status, 404, "remove is POST only");
assert.equal((await req("/sites/../remove", { method: "POST", headers: auth })).status, 404);
// reads and writes have separate limits
let readCalls = 0;
env.READ_LIMITER = { limit: async () => { readCalls++; return { success: false }; } };
assert.equal((await req("/overview", { headers: auth })).status, 429);
assert.equal((await req("/runs/demo-1/stop", { method: "POST", headers: auth })).status, 202, "write limit is separate");
assert.equal(readCalls, 1);
// ---------------------------------------------------------------- Cloudflare Access sign-in
const { resetKeyCache, verifyAccessJwt } = await import("./src/access.js");
const b64u = (bytes) => Buffer.from(bytes).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const pair = await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048,
  publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const other = await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048,
  publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const pub = await crypto.subtle.exportKey("jwk", pair.publicKey);
const TEAM = "https://fedfleet.cloudflareaccess.com", AUD = "aud-tag-1";
async function mint(claims, { key = pair.privateKey, kid = "k1", alg = "RS256" } = {}) {
  const now = Math.floor(Date.now() / 1000);
  const head = b64u(Buffer.from(JSON.stringify({ alg, kid })));
  const body = b64u(Buffer.from(JSON.stringify({ iss: TEAM, aud: [AUD], exp: now + 600, iat: now, ...claims })));
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key, new TextEncoder().encode(`${head}.${body}`));
  return `${head}.${body}.${b64u(new Uint8Array(sig))}`;
}
let certFetches = 0;
globalThis.fetch = async (u) => { certFetches++; assert.equal(u, `${TEAM}/cdn-cgi/access/certs`);
  return new Response(JSON.stringify({ keys: [{ ...pub, kid: "k1" }] })); };
resetKeyCache();
const aenv = { ...env, TEAM_DOMAIN: TEAM + "/", POLICY_AUD: AUD, READ_LIMITER: undefined };
env.CONTROL_API.fetch = async (u, init) => { calls.push({ u, init }); return new Response("{}", { status: 200 }); };
const areq = (path, opts = {}) => worker.fetch(new Request("https://gw.example" + path, opts), aenv);

let jwt = await mint({ email: "Rohaan@Example.com" });
r = await areq("/overview", { headers: { "cf-access-jwt-assertion": jwt, "x-fedfleet-user": "forged@evil" } });
assert.equal(r.status, 200);
assert.equal(calls.at(-1).init.headers.get("x-fedfleet-user"), "rohaan@example.com", "verified email, lower-cased");
assert.equal(calls.at(-1).init.headers.get("x-fedfleet-token-id"), null);
await areq("/overview", { headers: { "cf-access-jwt-assertion": jwt } });
assert.equal(certFetches, 1, "Access keys are cached");
jwt = await mint({ common_name: "abc123.access" });
await areq("/overview", { headers: { "cf-access-jwt-assertion": jwt } });
assert.equal(calls.at(-1).init.headers.get("x-fedfleet-user"), "service:abc123.access");

const refused = async (token, word) => {
  const res = await areq("/overview", { headers: { "cf-access-jwt-assertion": token } });
  assert.equal(res.status, 401, word);
  assert.match((await res.json()).error, new RegExp(word));
};
await refused(await mint({ email: "a@b.c" }, { key: other.privateKey }), "bad signature");
await refused(await mint({ email: "a@b.c", exp: Math.floor(Date.now() / 1000) - 3600 }), "expired");
await refused(await mint({ email: "a@b.c", aud: ["someone-else"] }), "wrong audience");
await refused(await mint({ email: "a@b.c", iss: "https://evil.cloudflareaccess.com" }), "wrong issuer");
await refused(await mint({ email: "a@b.c" }, { kid: "k9" }), "unknown signing key");
await refused(await mint({ email: "a@b.c" }, { alg: "HS256" }), "unexpected algorithm");
await refused("not.a.jwt", "malformed");
await refused(await mint({ sub: "nobody" }), "no identity");
const before = calls.length;
assert.equal((await areq("/overview", { headers: auth })).status, 401, "shared token refused once Access is on");
assert.equal((await areq("/overview")).status, 401);
aenv.ALLOW_API_TOKEN = "1";
assert.equal((await areq("/overview", { headers: auth })).status, 200, "allowed during the switch-over");
assert.match(calls.at(-1).init.headers.get("x-fedfleet-user"), /^token:[0-9a-f]{12}$/);
assert.equal(calls.length, before + 1, "nothing refused reached the API");
assert.equal((await verifyAccessJwt(await mint({ email: "x@y.z" }), aenv)).email, "x@y.z");
// rate limit is per person
const keys = [];
aenv.LIMITER = { limit: async ({ key }) => { keys.push(key); return { success: true }; } };
await areq("/runs/x/stop", { method: "POST", headers: { "cf-access-jwt-assertion": await mint({ email: "op@x.y" }) } });
assert.equal(keys.at(-1), "op@x.y:POST");
env.READ_LIMITER = undefined;
assert.equal((await req("/whoami", { headers: auth })).status, 200);
// console metrics and alerts
for (const p of ["/metrics/fedfleet-runs-mig", "/metrics/fedfleet-runs-e9/full-lr0.0005", "/alerts", "/audit"]) {
  assert.ok((await req(p, { headers: auth })).ok, p);
  assert.equal(calls.at(-1).u, "http://127.0.0.1:8088" + p);
}
assert.equal((await req("/metrics", { headers: auth })).status, 404);
assert.equal((await req("/alerts", { method: "POST", headers: auth })).status, 404);
// the console: static files with their own headers, no sign-in check here (Access guards the hostname)
const served = [];
env.ASSETS = { fetch: async (r) => { served.push(new URL(r.url).pathname); return new Response("<html>", { status: 200, headers: { "content-type": "text/html" } }); } };
const beforeConsole = calls.length;
r = await req("/console/");
assert.equal(r.status, 200);
assert.equal(served.at(-1), "/");
assert.match(r.headers.get("content-security-policy"), /default-src 'self'/);
assert.equal(r.headers.get("cache-control"), "no-cache");
r = await req("/console/assets/index-abc.js");
assert.equal(served.at(-1), "/assets/index-abc.js");
assert.match(r.headers.get("cache-control"), /immutable/);
assert.equal((await req("/console")).status, 301);
assert.equal((await req("/console/", { method: "POST", body: "x" })).status, 405);
const files = served.length;
assert.equal((await req("/console/../status")).status, 401, "normalised to /status, which needs sign-in");
assert.equal(served.length, files, "no console file for a path that leaves /console/");
assert.equal(calls.length, beforeConsole, "console files never reach the control API");
delete env.ASSETS;
assert.equal((await req("/console/")).status, 404);
console.log("ok gateway: console files, metrics and alerts routes, routes, token, origin key, body limit, rate limit, tunnel failure, v2 routes, query, read/write limits, Access sign-in");
