# Load tests (task 15.3)

Two k6 scripts, both read-only (they never start a run):

| Script | Runs on | Against | What it checks |
| --- | --- | --- | --- |
| `gateway.js` | the operator's laptop | the Cloudflare gateway | the per-caller read limit (120 a minute; per person with Access, per address without) engages; wrong credentials are refused (401, or 403 from Access); no 5xx |
| `control_api.js` (via `scripts/loadtest_api.sh`) | the aggregator | the control API on 127.0.0.1:8088 | response times and errors at 1, 10, 50 and 100 concurrent callers; the aggregator's CPU and the API's memory meanwhile |

The control API is tested directly because the gateway's limit stops any test from one caller at
120 reads and 10 writes a minute (20 a minute of each before 10 Dec 2026, when the earlier results
were measured); the gateway test checks that limit itself.

## Installing k6

- Laptop: `brew install k6`.
- Aggregator (arm64), nothing installed system-wide: download `k6-<version>-linux-arm64.tar.gz` and
  the release's checksums file from https://github.com/grafana/k6/releases into /tmp, check the
  sha256, unpack, and pass the binary's path to `scripts/loadtest_api.sh`. Delete it afterwards.

## Running

    FEDFLEET_TOKEN="$(cat ~/.fedfleet-api-token)" k6 run deploy/loadtest/gateway.js     # laptop, before Access
    FEDFLEET_ACCESS_ID="$(cat ~/.fedfleet-access-client-id)" FEDFLEET_ACCESS_SECRET="$(cat ~/.fedfleet-access-client-secret)" \
      k6 run deploy/loadtest/gateway.js                                                 # laptop, with Access
    ~/fedfleet/scripts/loadtest_api.sh /tmp/k6-<version>-linux-arm64/k6 a               # aggregator

`loadtest_api.sh` refuses to start while a run is unfinished, stops k6 early if more than 5% of
requests fail or the 95th percentile passes 20 s, and saves the k6 summary, vmstat and the API's
memory under `~/fedfleet-loadtest/<tag>/`. Requests carry the User-Agent `fedfleet-k6-loadtest/1.0`,
so they can be told apart in the audit log.
