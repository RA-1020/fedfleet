// Load test of the Cloudflare gateway (task 15.3), run from the operator's laptop:
//
//   FEDFLEET_TOKEN="$(cat ~/.fedfleet-api-token)" k6 run deploy/loadtest/gateway.js
//
// Read-only routes only (GET /status); it never starts a run. Two scenarios, one after the other:
//   ratelimit  one caller, 1 request a second for 40 s with the right token. The gateway allows
//              20 requests a minute per caller address and method, so about the first 20 should
//              answer 200 and the rest 429. Cloudflare documents its limiter as approximate (it
//              counts per location and may let a few extra through), so the check is "some 429s
//              and no 5xx", and the exact counts are reported, not asserted.
//   badtoken   20 requests with a wrong token: every one must be refused with 401. These are
//              refused before the limiter, so they are not counted against the 20.
// The token is read from the environment, never from the command line, and never printed.
import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const BASE = __ENV.FEDFLEET_GATEWAY || 'https://fedfleet-gateway.fedfleet-ra.workers.dev';
const TOKEN = __ENV.FEDFLEET_TOKEN || '';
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
    ratelimit: { executor: 'constant-arrival-rate', exec: 'rateLimit', rate: 1, timeUnit: '1s',
                 duration: '40s', preAllocatedVUs: 1, maxVUs: 1 },  // one VU: the counters below are per VU
    badtoken: { executor: 'per-vu-iterations', exec: 'badToken', vus: 1, iterations: 20,
                startTime: '45s' },
  },
  thresholds: {
    status_429: ['count>0'],          // the limiter must engage
    status_5xx: ['count==0'],         // and nothing may fail
    'checks{scenario:badtoken}': ['rate==1'],
  },
};

export function setup() {
  if (!TOKEN) throw new Error('FEDFLEET_TOKEN is not set (see the header of this file)');
}

function count(res) {
  if (res.status === 200) ok.add(1);
  else if (res.status === 429) limited.add(1);
  else if (res.status === 401) refused.add(1);
  else if (res.status >= 500) server.add(1);
}

export function rateLimit() {
  sent += 1;
  const res = http.get(`${BASE}/status`, { headers: { Authorization: `Bearer ${TOKEN}`, 'User-Agent': UA },
                                           tags: { name: 'GET /status' } });
  count(res);
  if (res.status === 429 && !sawLimit) { sawLimit = true; firstLimited.add(sent); }
  check(res, { '200 or 429': (r) => r.status === 200 || r.status === 429 });
}

export function badToken() {
  const res = http.get(`${BASE}/status`, { headers: { Authorization: 'Bearer not-the-token', 'User-Agent': UA },
                                           tags: { name: 'GET /status (wrong token)' } });
  count(res);
  check(res, { 'wrong token refused with 401': (r) => r.status === 401 });
}
