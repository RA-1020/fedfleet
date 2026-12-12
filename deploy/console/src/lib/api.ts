// The console's view of FedFleet. Pages call `api` and never know where answers come from:
//   live (lib/live.ts): the control API (deploy/control_api/app.py) through the gateway, which serves
//     the console and the API from the same address, so every call is a same-origin fetch that carries
//     Cloudflare Access's sign-in cookie and the browser never holds a token;
//   demo (lib/demo.ts): sample data, for the preview build (VITE_DEMO=1).

import * as React from "react"

export const DEMO = import.meta.env.VITE_DEMO === "1"

export interface RoundPoint {
  round: number
  accuracy: number | null
  bytesUp: number
  seconds: number | null
  replied: number
  asked: number
  note?: string
}

export interface RunSummary {
  id: string            // the API's name for the run (its folder under the aggregator's home)
  run: string           // the name people gave it
  task: string
  taskTitle: string
  mode: string
  compression: string
  privacy: string
  rounds: number
  targetRounds: number | null
  accuracy: number | null
  epsilon: number | null
  costUsd: number | null
  state: string
  stoppable: boolean
}

export interface Site {
  name: string
  nodeId: string | null
  machine: string
  residency: "apac" | "eu" | null
  status: string
  joined: boolean
  since: string
}

export interface JoinRequest {
  id: string
  site: string
  residency: "apac" | "eu"
  contact: string
  fingerprint: string
  status: "pending" | "approved" | "rejected"
  requestedAgo: string
}

export interface SpecLayer { layer: number; type: string; outShape: number[]; params: number }

export interface SpecSummary {
  hash: string
  name: string
  input: number[]
  classes: string[]
  params: number
  updateBytes: number
  status: "submitted" | "approved" | "rejected"
  submittedBy: string
  layers: SpecLayer[] | null   // null until the description is opened
}

export interface Alert {
  name: string
  state: "firing" | "pending" | "ok"
  summary: string
}

export interface Overview {
  aggregator: string
  updatedSecondsAgo: number
  live: RunSummary | null       // the run in progress, if any
  latest: RunSummary | null     // otherwise the most recent run with rounds
  rounds: RoundPoint[]          // rounds of live ?? latest
  sites: Site[]
  runs: RunSummary[]
  alerts: Alert[] | null        // null when Prometheus cannot be reached
  services: Record<string, string>
  azure: { power: string; minutesToday: number; budgetMinutes: number; usdPerHour: number | null; heldByPerson: boolean } | null
}

export interface Me {
  user: string
  role: "operator" | "member" | "system"
  mode: "single-account" | "roles"
}

export interface Task { name: string; title: string; description: string; supportsHeadOnly: boolean }

// The Metrics page: one row per round. Per-site values are under "train:<site>" and "turn:<site>".
export type MetricRow = {
  label: string
  round: number
  accuracy: number | null
  replied: number | null
  missing: number | null
  bytesUp: number | null
  seconds: number | null
  provider: number | null
  customer: number | null
  cumulative: number | null
  epsilon: number | null
  clipped: number | null
  resumed: boolean
} & Record<string, number | string | boolean | null>

export interface RunMetrics { rows: MetricRow[]; sites: string[]; dp: boolean; epsilonLimit: number | null }

export interface Estimate { seconds: number; bytesUp: number; providerUsd: number; customerUsd: number; samples: number }

export interface NewRun {
  name: string; task: string; rounds: number; minNodes: number; compression: string; waitForSites: boolean
  dp: "none" | "central" | "local"; noiseMultiplier: number; maxEpsilon: number; secagg: boolean
  specHash?: string; dataset?: string
}

export interface AuditEntry { time: number; user: string | null; method: string; path: string; status: number }

export interface Backend {
  me(): Promise<Me>
  overview(): Promise<Overview>
  run(id: string): Promise<{ run: RunSummary | null; rounds: RoundPoint[] }>
  metrics(id: string): Promise<RunMetrics>
  tasks(): Promise<Task[]>
  estimate(r: Pick<NewRun, "task" | "rounds" | "minNodes" | "compression" | "secagg" | "specHash">): Promise<Estimate | null>
  specs(): Promise<SpecSummary[]>
  spec(hash: string): Promise<SpecSummary>
  joins(): Promise<JoinRequest[]>
  audit(): Promise<AuditEntry[]>
  // Changes. Each resolves with a short message for the toast, or throws an Error with the API's reason.
  startRun(r: NewRun): Promise<{ id: string; message: string }>
  stopRun(id: string): Promise<string>
  site2(action: "start" | "stop"): Promise<string>
  submitSpec(json: string): Promise<string>
  decideSpec(hash: string, decision: "approve" | "reject"): Promise<string>
  addSite(j: { site: string; publicKey: string; residency: "apac" | "eu"; contact: string }): Promise<{ id: string; site: string; fingerprint: string }>
  decideJoin(id: string, decision: "approve" | "reject"): Promise<{ message: string; kit?: unknown }>
  removeSite(name: string): Promise<string>
}

import { demo } from "./demo"
import { live } from "./live"

export const api: Backend = DEMO ? demo : live

// Who is signed in, for hiding operator-only controls from members (the API refuses them anyway).
export const MeContext = React.createContext<Me | null>(null)
export const useMe = () => React.useContext(MeContext)
export const isOperator = (me: Me | null) => me?.role === "operator"

// "fedfleet-runs-mig" -> "mig"; sub-folder runs keep their path ("e9/full-lr0.0005").
export const shortName = (id: string) => id.replace(/^fedfleet-runs-?/, "") || id
export const runLink = (id: string) => `/runs/${encodeURIComponent(id)}`
