// D3 section 3.3: one load level of console users against the control API, run ON the aggregator
// by scripts/d3_load.sh (127.0.0.1:8088 with the origin key; through the gateway every test user
// would share one service token and be cut off at 120 reads a minute as a single caller).
//
// Each virtual user behaves like one open console tab on the Overview page (the busiest page):
// every 5 s it fetches /overview, /alerts and the latest run's rounds (/metrics/<run>), the three
// calls the console makes per refresh (deploy/console/src/lib/live.ts, overview()). On opening it
// fetches /whoami and /tasks once, like the console. Users start spread over the first 5 s so they
// do not all refresh in the same instant. Read-only: it never starts or stops anything.
//
//   FEDFLEET_USERS   number of users (set by d3_load.sh from the level)
//   FEDFLEET_SECONDS how long the level lasts
import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE = __ENV.FEDFLEET_API || 'http://127.0.0.1:8088';
const KEY = __ENV.FEDFLEET_ORIGIN_KEY || '';
const USERS = parseInt(__ENV.FEDFLEET_USERS || '1', 10);
const SECONDS = parseInt(__ENV.FEDFLEET_SECONDS || '180', 10);
const UA = 'fedfleet-k6-loadtest/1.0 (D3 3.3)';
const REFRESH = 5; // seconds, as the console

export const options = {
  scenarios: { users: { executor: 'constant-vus', vus: USERS, duration: `${SECONDS}s`, gracefulStop: '10s' } },
  // This is the live aggregator: stop early if the API starts failing or crawling.
  thresholds: {
    http_req_failed: [{ threshold: 'rate<0.05', abortOnFail: true, delayAbortEval: '15s' }],
    http_req_duration: [{ threshold: 'p(95)<20000', abortOnFail: true, delayAbortEval: '15s' }],
  },
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
};

function get(path, name) {
  const user = `loadtest-user-${__VU}`;
  const res = http.get(`${BASE}${path}`, {
    headers: { 'X-FedFleet-Origin-Key': KEY, 'X-FedFleet-User': user, 'User-Agent': UA },
    tags: { name },
  });
  check(res, { 'status 200': (r) => r.status === 200 });
  return res;
}

export function setup() {
  if (!KEY) throw new Error('FEDFLEET_ORIGIN_KEY is not set (run through scripts/d3_load.sh)');
}

let opened = false;
export default function () {
  if (!opened) {
    sleep(Math.random() * REFRESH); // spread the users out
    get('/whoami', 'GET /whoami');
    get('/tasks', 'GET /tasks');
    opened = true;
  }
  const t0 = Date.now();
  const o = get('/overview', 'GET /overview');
  get('/alerts', 'GET /alerts');
  // The Overview chart shows the live run, or else the latest run with rounds.
  let run = null;
  try {
    const runs = o.json('runs') || [];
    const live = runs.find((r) => r.stoppable && r.state !== 'queued');
    run = (live || runs.find((r) => (r.last_round || r.rounds || 0) > 0) || {}).run || null;
  } catch (e) { run = null; }
  if (run) {
    const p = `/metrics/${String(run).split('/').map(encodeURIComponent).join('/')}`;
    const m = http.get(`${BASE}${p}`, {
      headers: { 'X-FedFleet-Origin-Key': KEY, 'X-FedFleet-User': `loadtest-user-${__VU}`, 'User-Agent': UA },
      tags: { name: 'GET /metrics/<run>' },
    });
    // a run with no rounds file yet answers 404 "no such run"; the console treats that as no rounds
    check(m, { 'metrics 200 or 404': (r) => r.status === 200 || r.status === 404 });
  }
  const spent = (Date.now() - t0) / 1000;
  sleep(Math.max(0, REFRESH - spent));
}
