// Load test of the Cloudflare gateway (task 15.3), run from the operator's laptop:
//
//   Before Cloudflare Access:  FEDFLEET_TOKEN="$(cat ~/.fedfleet-api-token)" k6 run deploy/loadtest/gateway.js
//   With Access:               FEDFLEET_ACCESS_ID="$(cat ~/.fedfleet-access-client-id)" \
//                              FEDFLEET_ACCESS_SECRET="$(cat ~/.fedfleet-access-client-secret)" k6 run ...
//
// Read-only routes only (GET /status); it never starts a run. Two scenarios, one after the other:
//   ratelimit  one caller, 3 requests a second for 60 s (180) with valid credentials. The gateway
//              allows 120 reads a minute per caller (per person or service token with Access, per
//              address without), so about the first 120 should answer 200 and the rest 429.
//              Cloudflare documents its limiter as approximate (it counts per location and may
//              let a few extra through), so the check is "some 429s and no 5xx", and the exact
//              counts are reported, not asserted.
//   badtoken   20 requests with wrong credentials: every one must be refused, with 401 from the
//              gateway, or 403 from Cloudflare Access itself when Access is on (it stops them
//              before the gateway). Refused requests are not counted against the limit.
// Credentials are read from the environment, never from the command line, and never printed.
import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const BASE = __ENV.FEDFLEET_GATEWAY || 'https://fedfleet-gateway.fedfleet-ra.workers.dev';
const TOKEN = __ENV.FEDFLEET_TOKEN || '';
const ACCESS_ID = __ENV.FEDFLEET_ACCESS_ID || '';
const ACCESS_SECRET = __ENV.FEDFLEET_ACCESS_SECRET || '';
function auth() {
  const h = {};
  if (ACCESS_ID && ACCESS_SECRET) { h['CF-Access-Client-Id'] = ACCESS_ID; h['CF-Access-Client-Secret'] = ACCESS_SECRET; }
  if (TOKEN) h.Authorization = `Bearer ${TOKEN}`;
  return h;
}
const UA = 'fedfleet-k6-loadtest/1.0 (task 15.3)';

const ok = new Counter('status_200');
const limited = new Counter('status_429');
const refused = new Counter('status_401');
const server = new Counter('status_5xx');
const firstLimited = new Trend('first_429_at_request');
let sent = 0;
let sawLimit = false;

export const options = {
  scenarios: {
    ratelimit: { executor: 'constant-arrival-rate', exec: 'rateLimit', rate: 3, timeUnit: '1s',
                 duration: '60s', preAllocatedVUs: 1, maxVUs: 1 },  // one VU: the counters below are per VU
    badtoken: { executor: 'per-vu-iterations', exec: 'badToken', vus: 1, iterations: 20,
                startTime: '65s' },
  },
  thresholds: {
    status_429: ['count>0'],          // the limiter must engage
    status_5xx: ['count==0'],         // and nothing may fail
    'checks{scenario:badtoken}': ['rate==1'],
  },
};

export function setup() {
  if (!TOKEN && !(ACCESS_ID && ACCESS_SECRET)) {
    throw new Error('set FEDFLEET_TOKEN, or FEDFLEET_ACCESS_ID and FEDFLEET_ACCESS_SECRET (see the header of this file)');
  }
}

function count(res) {
  if (res.status === 200) ok.add(1);
  else if (res.status === 429) limited.add(1);
  else if (res.status === 401 || res.status === 403) refused.add(1);
  else if (res.status >= 500) server.add(1);
}

export function rateLimit() {
  sent += 1;
  const res = http.get(`${BASE}/status`, { headers: { ...auth(), 'User-Agent': UA },
                                           tags: { name: 'GET /status' } });
  count(res);
  if (res.status === 429 && !sawLimit) { sawLimit = true; firstLimited.add(sent); }
  check(res, { '200 or 429': (r) => r.status === 200 || r.status === 429 });
}

export function badToken() {
  const res = http.get(`${BASE}/status`, { headers: { Authorization: 'Bearer not-the-token', 'User-Agent': UA },
                                           tags: { name: 'GET /status (wrong token)' } });
  count(res);
  check(res, { 'wrong credentials refused (401 gateway, 403 Access)': (r) => r.status === 401 || r.status === 403 });
}
