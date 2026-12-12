// Sample data for the preview build (VITE_DEMO=1). Where FedFleet has measured a figure it is
// used as measured: run mig's accuracy by round (13.4 migration drill, 10 Dec 2026), 84,744 B
// per head-only round from 3 sites, the local-DP runs' accuracy and epsilon (8 Dec 2026), the
// tab-mlp description's accuracy (C1 live test), the B2s list price, the alert rule names. Times,
// costs and per-site series are illustrative; the preview says so in the sidebar.

import type { Alert, Backend, JoinRequest, MetricRow, Overview, RoundPoint, RunSummary, Site, SpecSummary } from "./api"

const wait = <T,>(v: T, ms = 120) => new Promise<T>((ok) => setTimeout(() => ok(v), ms))

const migAcc = [0.48025, 0.4915, 0.497, 0.50875, 0.51, 0.511]
const migSeconds = [33.1, 2.2, 2.0, 2.4, 2.1, 2.0]
const migRounds: RoundPoint[] = migAcc.map((a, i) => ({
  round: i + 1, accuracy: a, bytesUp: 84744, seconds: migSeconds[i], replied: 3, asked: 3,
  note: i === 2 ? "Checkpoint before the move" : i === 3 ? "Resumed on the rebuilt aggregator" : undefined,
}))

const run = (r: Partial<RunSummary> & Pick<RunSummary, "run">): RunSummary => ({
  id: `fedfleet-runs-${r.run}`, task: "radioml-vit", taskTitle: "Radio signals", mode: "head-only", compression: "none",
  privacy: "None", rounds: 5, targetRounds: 5, accuracy: null, epsilon: null, costUsd: null,
  state: "finished", stoppable: false, ...r,
})

const runs: RunSummary[] = [
  run({ run: "mig", rounds: 6, targetRounds: 6, accuracy: 0.511, costUsd: 0.00062, state: "running", stoppable: true }),
  run({ run: "tab-mlp", task: "model-spec", taskTitle: "Your model: tab-mlp", mode: "full-model", rounds: 4, targetRounds: 4, accuracy: 0.9167, costUsd: 0.00031 }),
  run({ run: "dp-local-z2.36", privacy: "Local DP", accuracy: 0.0795, epsilon: 10.04, costUsd: 0.00048 }),
  run({ run: "dp-local-z0.2", privacy: "Local DP", accuracy: 0.1875, epsilon: 354.86, costUsd: 0.00047 }),
  run({ run: "dp-local-z0.05", privacy: "Local DP", accuracy: 0.4525, epsilon: 4511.78, costUsd: 0.00047 }),
  run({ run: "cifar-int8", task: "cifar10-cnn", taskTitle: "Images (CIFAR-10)", mode: "full-model", compression: "int8", rounds: 3, targetRounds: 3, accuracy: 0.3167, costUsd: 0.00055 }),
]

const sites: Site[] = [
  { name: "site-0", nodeId: null, machine: "mac-islamabad", residency: null, status: "online", joined: false, since: "Nov 2026" },
  { name: "site-1", nodeId: null, machine: "mac-islamabad", residency: null, status: "online", joined: false, since: "Nov 2026" },
  { name: "site-2", nodeId: null, machine: "azure-b2s-indiasouthcentral", residency: null, status: "online", joined: false, since: "Nov 2026" },
  { name: "clinic-b", nodeId: null, machine: "Joined site", residency: "apac", status: "offline", joined: true, since: "11 Dec 2026" },
]

const ruleSummaries: [string, string][] = [
  ["FedFleetServiceDown", "service is not running on the aggregator"],
  ["FedFleetExporterDown", "Prometheus cannot scrape the FedFleet exporter"],
  ["FedFleetSiteMissing", "A site asked in the latest round did not reply"],
  ["FedFleetPrivacyBudgetNearlySpent", "A DP run is close to its epsilon limit"],
  ["FedFleetRoundSlow", "A round is close to its time limit"],
  ["FedFleetRoundCostHigh", "Round cost is above the expected range"],
  ["FedFleetElasticSiteNotJoined", "The Azure site did not join after it started"],
  ["FedFleetElasticBudgetSpent", "Today's Azure minutes are used up"],
  ["FedFleetStateSnapshotStale", "The state snapshot is old"],
  ["FedFleetClusterCertRestartDue", "The cluster's SuperLink has a renewed certificate: restart it before the old one expires"],
  ["FedFleetClusterCertExpiring", "A cluster certificate expires within 7 days"],
  ["FedFleetRestartPending", "A service is waiting for a restart after updates"],
  ["FedFleetRebootRequired", "The aggregator needs a reboot"],
  ["FedFleetSecurityUpdatesPending", "Security updates are waiting"],
  ["FedFleetPatchStatusStale", "Patch status was not checked within the hour"],
]
const alerts: Alert[] = ruleSummaries.map(([name, summary]) => ({
  name, summary, state: name === "FedFleetClusterCertRestartDue" ? "firing" : "ok",
}))

const services = Object.fromEntries(["fedfleet-superlink", "fedfleet-exporter", "fedfleet-backup", "prometheus",
  "grafana-server", "fedfleet-control-api", "fedfleet-elastic", "cloudflared", "tailscaled", "k3s"].map((s) => [s, "active"]))

const overview: Overview = {
  aggregator: "Oracle A1, Mumbai",
  updatedSecondsAgo: 4,
  live: runs[0],
  latest: runs[0],
  rounds: migRounds,
  sites,
  runs,
  alerts,
  services,
  azure: { power: "running", minutesToday: 42, budgetMinutes: 180, usdPerHour: 0.0448, heldByPerson: false },
}

const specs: SpecSummary[] = [
  {
    hash: "c4e1a09b7d22f0e19a6b3c5d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f", name: "xray-cnn", input: [1, 64, 64], // pragma: allowlist secret (sample hash)
    classes: ["normal", "pneumonia"], params: 32930, updateBytes: 131720, status: "submitted", submittedBy: "researcher at clinic-b",
    layers: [
      { layer: 1, type: "conv2d", outShape: [16, 64, 64], params: 160 },
      { layer: 2, type: "relu", outShape: [16, 64, 64], params: 0 },
      { layer: 3, type: "maxpool2d", outShape: [16, 32, 32], params: 0 },
      { layer: 4, type: "flatten", outShape: [16384], params: 0 },
      { layer: 5, type: "linear", outShape: [2], params: 32770 },
    ],
  },
  {
    hash: "85b3274dc878a1f2e3d4c5b6a7980f1e2d3c4b5a69788f7e6d5c4b3a29180f7e", name: "tab-mlp", input: [4], // pragma: allowlist secret (sample hash)
    classes: ["no", "yes"], params: 114, updateBytes: 456, status: "approved", submittedBy: "rohaan",
    layers: [
      { layer: 1, type: "linear", outShape: [16], params: 80 },
      { layer: 2, type: "relu", outShape: [16], params: 0 },
      { layer: 3, type: "linear", outShape: [2], params: 34 },
    ],
  },
]

const joins: JoinRequest[] = [
  { id: "aaaaaaaaaaaaaaaa", site: "hospital-a", residency: "apac", contact: "IT team, hospital-a",
    fingerprint: "SHA256:Qm7v…sample", status: "pending", requestedAgo: "12 minutes ago" },
]

// Metrics for one run. mig: accuracy as measured, other values illustrative. A DP run: epsilon as measured.
const eps = [4.49, 6.35, 7.78, 8.98, 10.04]
function metricsFor(id: string) {
  const r = runs.find((x) => x.id === id) ?? runs[0]
  const n = r.run === "mig" ? 6 : r.rounds
  const dp = r.epsilon != null
  let total = 0
  const rows = Array.from({ length: n }, (_, i): MetricRow => {
    const provider = 0.00009 + i * 0.000002, customer = 0.00004
    total += provider + customer
    const missingSite2 = r.run === "mig" ? false : i === 1
    return {
      label: `${i + 1}`, round: i + 1,
      accuracy: r.run === "mig" ? migAcc[i] : r.accuracy != null ? +(r.accuracy * (0.7 + (0.3 * (i + 1)) / n)).toFixed(4) : null,
      replied: missingSite2 ? 2 : 3, missing: missingSite2 ? 1 : 0,
      bytesUp: 84744, seconds: r.run === "mig" ? migSeconds[i] : [31.8, 2.3, 2.1, 2.2, 2.0, 2.1][i % 6],
      provider, customer, cumulative: total,
      epsilon: dp ? eps[i % eps.length] : null, clipped: dp ? [3, 3, 2, 3, 3][i % 5] : null,
      resumed: r.run === "mig" && i === 3,
      "train:site-0": [1.9, 0.8, 0.8, 0.9, 0.8, 0.8][i % 6], "train:site-1": [1.7, 0.7, 0.8, 0.8, 0.7, 0.7][i % 6],
      "train:site-2": missingSite2 ? null : [13.3, 1.4, 1.3, 1.5, 1.4, 1.3][i % 6],
      "turn:site-0": [30.1, 1.4, 1.3, 1.5, 1.4, 1.3][i % 6], "turn:site-1": [29.8, 1.3, 1.3, 1.4, 1.3, 1.3][i % 6],
      "turn:site-2": missingSite2 ? null : [32.0, 1.6, 1.5, 1.8, 1.6, 1.5][i % 6],
    }
  })
  return { rows, sites: ["site-0", "site-1", "site-2"], dp, epsilonLimit: null }
}

export const demo: Backend = {
  me: () => wait({ user: "rohaan", role: "operator", mode: "roles" }),
  overview: () => wait(overview),
  run: (id) => {
    const r = runs.find((x) => x.id === id) ?? null
    return wait({ run: r, rounds: !r ? [] : r.run === "mig" ? migRounds : migRounds.slice(0, r.rounds) })
  },
  metrics: (id) => wait(metricsFor(id)),
  tasks: () => wait([
    { name: "radioml-vit", title: "Radio signals", description: "Tiny ViT on RadioML spectrograms, 11 classes.", supportsHeadOnly: true },
    { name: "cifar10-cnn", title: "Images (CIFAR-10)", description: "Small CNN on CIFAR-10, 10 classes.", supportsHeadOnly: false },
    { name: "model-spec", title: "Your model", description: "A model description you approved; runs only on sites that approved it too.", supportsHeadOnly: false },
  ]),
  estimate: (r) => wait({ seconds: 2.2 * r.rounds + 30, bytesUp: 28248 * r.minNodes * r.rounds * (r.compression === "none" ? 1 : 0.25),
    providerUsd: 0.00009 * r.rounds, customerUsd: 0.00004 * r.rounds, samples: 4 }),
  specs: () => wait(specs),
  spec: (hash) => wait(specs.find((s) => s.hash === hash) ?? specs[0]),
  joins: () => wait(joins),
  audit: () => wait([
    { time: Date.now() / 1000 - 120, user: "rohaan", method: "POST", path: "/runs", status: 202 },
    { time: Date.now() / 1000 - 600, user: "researcher@clinic-b.example", method: "POST", path: "/specs", status: 201 },
    { time: Date.now() / 1000 - 1500, user: "system", method: "POST", path: "/runs", status: 409 },
    { time: Date.now() / 1000 - 3200, user: "researcher@clinic-b.example", method: "POST", path: "/runs", status: 403 },
  ]),
  startRun: (r) => wait({ id: `fedfleet-runs-${r.name}`, message: `Run ${r.name} started (sample: nothing ran)` }, 400),
  stopRun: (id) => wait(`Run ${id.replace(/^fedfleet-runs-/, "")} stopped (sample)`, 400),
  site2: (a) => wait(a === "stop" ? "Deallocation requested (sample)" : "Start requested (sample)", 400),
  submitSpec: () => wait("Model submitted (sample)", 400),
  decideSpec: (_h, d) => wait(d === "approve" ? "Model approved (sample)" : "Model rejected (sample)", 400),
  addSite: (j) => wait({ id: "bbbbbbbbbbbbbbbb", site: j.site, fingerprint: "SHA256:sample-fingerprint" }, 400),
  decideJoin: (_id, d) => wait(d === "approve" ? { message: "hospital-a approved (sample)", kit: { sample: true } } : { message: "hospital-a rejected (sample)" }, 400),
  removeSite: (n) => wait(`${n} removed (sample)`, 400),
}
