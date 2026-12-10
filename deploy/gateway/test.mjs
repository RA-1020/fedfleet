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

assert.equal((await req("/")).status, 200);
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
console.log("ok gateway: routes, token, origin key, body limit, rate limit, tunnel failure, v2 routes, query, read/write limits");
