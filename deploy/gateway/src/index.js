// FedFleet gateway (WBS 12.1, minimal): the public way into the control API.
// 1. Only allow-listed routes pass. 2. The caller must send `Authorization: Bearer <API_TOKEN>`.
// 3. A per-caller rate limit applies. 4. The request goes to the control API on the Oracle VM
//    through a Workers VPC Service (a Cloudflare Tunnel from the VM; no public address, no
//    inbound port), with the origin key the API checks.
// Secrets (wrangler secret put): API_TOKEN, ORIGIN_KEY. Bindings (wrangler.toml): CONTROL_API,
// LIMITER (writes: POST, 10 a minute) and READ_LIMITER (reads: GET, 120 a minute, enough for the
// console polling every few seconds).

const ROUTES = [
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
      return json(200, { service: "FedFleet gateway", routes: ROUTES.map(([m, r]) => `${m} ${r.source}`) });
    }
    if (url.pathname.includes("..") || !ROUTES.some(([m, r]) => m === request.method && r.test(url.pathname))) {
      return json(404, { error: "no such route" });
    }
    if (!env.API_TOKEN || !env.ORIGIN_KEY) return json(503, { error: "gateway secrets not set" });
    const auth = request.headers.get("authorization") || "";
    const token = auth.startsWith("Bearer ") ? auth.slice(7) : "";
    if (!token || !sameToken(token, env.API_TOKEN)) return json(401, { error: "missing or wrong token" });

    const limiter = request.method === "GET" ? (env.READ_LIMITER || env.LIMITER) : env.LIMITER;
    if (limiter) {
      const key = request.headers.get("cf-connecting-ip") || "unknown";
      const { success } = await limiter.limit({ key: `${key}:${request.method}` });
      if (!success) return json(429, { error: "rate limit exceeded, try again in a minute" });
    }
    let search = "";
    if (QUERY_ROUTES.has(url.pathname) && url.search) {
      if (!QUERY_OK.test(url.search)) return json(400, { error: "bad query string" });
      search = url.search;
    }

    // Who is calling, for the control API's audit log: the caller's address and client as
    // Cloudflare saw them, and a short fingerprint of the token (never the token itself).
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token)));
    const tokenId = Array.from(digest.slice(0, 6), (b) => b.toString(16).padStart(2, "0")).join("");
    const headers = new Headers({
      "x-fedfleet-origin-key": env.ORIGIN_KEY,
      "x-fedfleet-client-ip": request.headers.get("cf-connecting-ip") || "unknown",
      "x-fedfleet-client-agent": (request.headers.get("user-agent") || "").slice(0, 200),
      "x-fedfleet-token-id": tokenId,
    });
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
