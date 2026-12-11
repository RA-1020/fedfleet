# FedFleet console

The web console: start and stop runs, approve models and sites, watch training, cost and privacy,
and operate the Azure site. React and TypeScript (Vite), shadcn components and Recharts.

It talks only to the control API (`deploy/control_api`), through the gateway, which serves the
console and the API from one address. Cloudflare Access signs each person in; the API decides
what they may do from `/etc/fedfleet/roles.json` (operators start, stop and approve; members see
everything and may submit models). The browser holds no token or key.

| Page | What it uses |
|---|---|
| Overview | `GET /overview`, `GET /alerts`, `GET /metrics/<run>` for the latest run's chart |
| Runs, a run | `GET /overview`, `GET /metrics/<run>`; Stop run: `POST /runs/<name>/stop` |
| New run | `GET /tasks`, `GET /specs`, `GET /estimate`; Start run: `POST /runs` (queued if another run is in progress) |
| Models | `GET /specs`, `GET /specs/<hash>`; `POST /specs`, `POST /specs/<hash>/approve\|reject` |
| Sites | `GET /overview`, `GET /joins`; `POST /joins/<id>/approve\|reject` (the startup kit is shown once and saved as a file), `POST /sites/<name>/remove` |
| Metrics | `GET /metrics/<run>` (the values Grafana plots, by round), `GET /alerts` |
| Operations | `GET /overview`, `GET /audit`; `POST /operations/site2` with a typed confirmation |

Grafana stays installed on the aggregator; the Metrics page shows the same series from the same
records, by round.

## Build and run

```
npm ci
npm run build                      # the live console, to dist/ (the gateway serves it)
VITE_DEMO=1 npm run build          # the preview: sample data, no API, every change pretend
VITE_DEMO=1 npm run dev            # the preview with live reload
```

Deploying: build, then `npx wrangler deploy` in `deploy/gateway` (see its README).

`src/lib/api.ts` defines what the pages need; `src/lib/live.ts` turns the API's answers into it
and `src/lib/demo.ts` answers with sample data. In the preview, measured figures are used where
FedFleet has them (noted in `demo.ts`); times, costs and per-site series are illustrative.

Chart colours are one hue per kind of value (accuracy, data sent, time, cost, privacy, sites),
checked together for colour-blind separation and contrast on white (`src/index.css`).
