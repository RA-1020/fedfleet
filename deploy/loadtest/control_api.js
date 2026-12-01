// Load test of the control API itself (task 15.3), run ON the aggregator by
// scripts/loadtest_api.sh, against 127.0.0.1:8088 with the origin key (the gateway's per-caller
// limit would otherwise stop any test from one address at 20 requests a minute).
//
// Read-only routes only: GET /status (70%) and GET /runs (30%); it never starts a run. Note that
// GET /status asks systemd for the state of 7 services on every call, so it costs more than it looks.
// Four load levels, 45 s each, one after the other: 1, 10, 50 and 100 concurrent callers, each
// waiting 0.5 to 1.5 s between requests. Every request is tagged with its level, so the summary
// gives response times and errors per level. User-Agent marks the requests in the audit log.
import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE = __ENV.FEDFLEET_API || 'http://127.0.0.1:8088';
const KEY = __ENV.FEDFLEET_ORIGIN_KEY || '';
const UA = 'fedfleet-k6-loadtest/1.0 (task 15.3)';
const LEVELS = [1, 10, 50, 100];
const STEP = 45; // seconds per level

const scenarios = {};
// Stop the whole test early if the API starts failing or crawling: this is the live aggregator.
const thresholds = {
  http_req_failed: [{ threshold: 'rate<0.05', abortOnFail: true, delayAbortEval: '10s' }],
  http_req_duration: [{ threshold: 'p(95)<20000', abortOnFail: true, delayAbortEval: '10s' }],
};
LEVELS.forEach((vus, i) => {
  scenarios[`vus_${vus}`] = { executor: 'constant-vus', exec: 'call', vus, duration: `${STEP}s`,
                              startTime: `${i * (STEP + 5)}s`, tags: { level: String(vus) } };
  // a threshold per level makes the summary print that level's figures separately
  thresholds[`http_req_duration{level:${vus}}`] = ['p(95)<30000'];
  thresholds[`http_req_failed{level:${vus}}`] = ['rate<0.01'];
});
export const options = { scenarios, thresholds, summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'] };

export function setup() {
  if (!KEY) throw new Error('FEDFLEET_ORIGIN_KEY is not set (run through scripts/loadtest_api.sh)');
}

export function call() {
  const route = Math.random() < 0.7 ? '/status' : '/runs';
  const res = http.get(`${BASE}${route}`, { headers: { 'X-FedFleet-Origin-Key': KEY, 'User-Agent': UA },
                                            tags: { name: `GET ${route}` } });
  check(res, { '200': (r) => r.status === 200 });
  sleep(0.5 + Math.random());
}
