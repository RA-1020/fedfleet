// The live console: the control API's answers (snake_case, as deploy/control_api/app.py returns
// them) turned into the console's types. Every call is same-origin, through the gateway.

import type {
  Alert, AuditEntry, Backend, Estimate, JoinRequest, Me, MetricRow, Overview, RoundPoint, RunMetrics,
  RunSummary, Site, SpecSummary, Task,
} from "./api"

type J = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

async function call(method: "GET" | "POST", path: string, body?: unknown): Promise<J> {
  let r: Response
  try {
    r = await fetch(path, {
      method, credentials: "same-origin",
      headers: { Accept: "application/json", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    // When the Access session ends, Cloudflare answers with a redirect to its sign-in page, which
    // the browser will not follow for a script: the call fails without a status.
    throw new Error("Lost contact with FedFleet. Your sign-in may have expired: reload the page to sign in again.")
  }
  let data: J = {}
  try { data = await r.json() } catch { /* not JSON: keep the status */ }
  if (!r.ok) {
    // The API explains refusals in "detail" (FastAPI) and the gateway in "error".
    const why = typeof data.detail === "string" ? data.detail : data.error ?? (Array.isArray(data.detail) ? data.detail.map((d: J) => d.msg).join("; ") : "")
    if (r.status === 401) throw new Error("Not signed in. Reload the page to sign in through Cloudflare Access.")
    if (r.status === 403) throw new Error(why || "This needs the operator role.")
    if (r.status === 429) throw new Error("Too many requests. Wait a minute and try again.")
    throw new Error(why || `${method} ${path} failed (${r.status})`)
  }
  return data
}
const get = (p: string) => call("GET", p)
const runPath = (id: string) => `/metrics/${id.split("/").map(encodeURIComponent).join("/")}`
// A run that has just started has no rounds file yet: that is "no rounds", not an error.
const roundsOf = (id: string) => get(runPath(id)).catch((e: Error) => { if (/no such run/i.test(e.message)) return { rounds: [] }; throw e })
const post = (p: string, body?: unknown) => call("POST", p, body ?? {})

const short = (id: string) => id.replace(/^fedfleet-runs-?/, "") || id
const ago = (t: number | null | undefined) => {
  if (!t) return ""
  const s = Math.max(0, Date.now() / 1000 - t)
  if (s < 90) return "just now"
  if (s < 5400) return `${Math.round(s / 60)} minutes ago`
  if (s < 129600) return `${Math.round(s / 3600)} hours ago`
  return `${Math.round(s / 86400)} days ago`
}
const day = (t: number | string | null | undefined) => {
  if (t == null || t === "") return ""
  const d = typeof t === "number" ? new Date(t * 1000) : new Date(t)
  return isNaN(+d) ? String(t) : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })
}

// Task titles change rarely: read once per page load.
let taskCache: Promise<Task[]> | null = null
const tasks = (): Promise<Task[]> => (taskCache ??= get("/tasks").then((d) => (d.tasks as J[]).map((t) => ({
  name: t.name, title: t.title, description: t.description, supportsHeadOnly: Boolean(t.supports_head_only),
}))).catch((e) => { taskCache = null; throw e }))

function toRun(r: J, titles: Map<string, string>): RunSummary {
  const dp = r.dp_mode ? `${r.dp_mode === "local" ? "Local" : "Central"} DP` : "None"
  return {
    id: r.run, run: short(r.run), task: r.task, taskTitle: titles.get(r.task) ?? r.task,
    mode: r.mode ?? "", compression: r.compression ?? "none",
    privacy: r.secagg ? (dp === "None" ? "SecAgg" : `${dp}, SecAgg`) : dp,
    rounds: r.last_round ?? r.rounds ?? 0, targetRounds: r.target_rounds ?? null,
    accuracy: r.final_acc ?? null, epsilon: r.epsilon ?? null, costUsd: r.total_usd ?? null,
    state: r.state ?? "finished", stoppable: Boolean(r.stoppable),
  }
}

const toRound = (x: J): RoundPoint => ({
  round: x.round, accuracy: x.accuracy ?? null, bytesUp: x.bytes_up ?? 0, seconds: x.seconds ?? null,
  replied: x.replied ?? 0, asked: x.asked ?? 0, note: x.resumed ? "Resumed after a restart" : undefined,
})

function toSite(n: J): Site {
  return {
    // A built-in site is named after its first round; until then, by the end of its Flower node id.
    name: n.name ?? `node …${String(n.node_id).slice(-4)}`, nodeId: n.node_id != null ? String(n.node_id) : null,
    machine: n.joined ? "Joined site" : n.machine ?? "Built-in site",
    residency: n.residency ?? null, status: n.removed ? "removed" : n.status ?? "unknown",
    joined: Boolean(n.joined), since: day(n.created_at),
  }
}

async function alerts(): Promise<Alert[] | null> {
  try {
    const a = await get("/alerts")
    return (a.alerts as J[]).map((x) => ({
      name: x.name, state: x.state === "firing" ? "firing" : x.state === "pending" ? "pending" : "ok",
      // A firing rule's own instances carry the summary with its labels filled in.
      summary: (x.state !== "inactive" && x.instances?.[0]?.summary) || x.summary || x.name,
    }))
  } catch {
    return null
  }
}

async function metrics(id: string): Promise<RunMetrics> {
  const m = await roundsOf(id)
  const siteSet = new Set<string>()
  const rows = (m.rounds as J[]).map((x): MetricRow => {
    const row: MetricRow = {
      label: String(x.round), round: x.round, accuracy: x.accuracy ?? null,
      replied: x.replied ?? null, missing: x.asked != null && x.replied != null ? Math.max(0, x.asked - x.replied) : null,
      bytesUp: x.bytes_up ?? null, seconds: x.seconds ?? null,
      provider: x.provider_usd ?? null, customer: x.customer_usd ?? null, cumulative: x.cumulative_usd ?? null,
      epsilon: x.epsilon ?? null, clipped: x.sites_clipped ?? null, resumed: Boolean(x.resumed),
    }
    for (const [site, v] of Object.entries((x.sites ?? {}) as Record<string, J>)) {
      siteSet.add(site)
      row[`train:${site}`] = v.train_seconds ?? null
      row[`turn:${site}`] = v.turnaround_seconds ?? null
    }
    return row
  })
  const limits = (m.rounds as J[]).map((x) => x.max_epsilon).filter((v) => typeof v === "number" && v > 0)
  return {
    rows, sites: [...siteSet].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })),
    dp: rows.some((r) => r.epsilon != null), epsilonLimit: limits.length ? limits[limits.length - 1] : null,
  }
}

async function overview(): Promise<Overview> {
  const [o, t, al] = await Promise.all([get("/overview"), tasks().catch(() => [] as Task[]), alerts()])
  const titles = new Map(t.map((x) => [x.name, x.title]))
  const runs = (o.runs as J[]).map((r) => toRun(r, titles))
  const live = runs.find((r) => r.stoppable && r.state !== "queued") ?? null
  const latest = live ?? runs.find((r) => r.rounds > 0) ?? null
  let rounds: RoundPoint[] = []
  if (latest) {
    try {
      rounds = ((await roundsOf(latest.id)).rounds as J[]).map(toRound)
    } catch { /* the chart is left out */ }
  }
  const az = o.sites?.azure_site as J | null
  const lr = o.status?.latest_round as J | null
  return {
    aggregator: "Oracle A1",
    updatedSecondsAgo: lr?.age_seconds != null ? Math.round(lr.age_seconds) : 0,
    live, latest, rounds,
    sites: ((o.sites?.sites ?? []) as J[]).filter((n) => !n.removed).map(toSite)
      .sort((a, b) => Number(a.joined) - Number(b.joined) || a.name.localeCompare(b.name, undefined, { numeric: true })),
    runs, alerts: al, services: o.status?.services ?? {},
    azure: az ? {
      power: az.vm_power ?? "unknown", minutesToday: Math.round(az.vm_minutes_today ?? 0),
      budgetMinutes: az.budget_minutes_per_day ?? 0, usdPerHour: az.usd_per_hour ?? null, heldByPerson: Boolean(az.held_by_person),
    } : null,
  }
}

const toSpec = (s: J): SpecSummary => ({
  hash: s.hash, name: s.name, input: s.input, classes: s.classes, params: s.params, updateBytes: s.update_bytes,
  status: s.status, submittedBy: s.submitted_by ?? "",
  layers: s.layers ? (s.layers as J[]).map((l) => ({ layer: l.layer, type: l.type, outShape: l.out_shape, params: l.params })) : null,
})

export const live: Backend = {
  me: async (): Promise<Me> => {
    const w = await get("/whoami")
    return { user: w.user, role: w.role, mode: w.mode }
  },
  overview,
  // A run's page needs only the run list and its own rounds: two calls per refresh, not the Overview's four.
  run: async (id) => {
    const [o, t, m] = await Promise.all([get("/overview"), tasks().catch(() => [] as Task[]), roundsOf(id)])
    const titles = new Map(t.map((x) => [x.name, x.title]))
    const r = (o.runs as J[]).find((x) => x.run === id)
    return { run: r ? toRun(r, titles) : null, rounds: (m.rounds as J[]).map(toRound) }
  },
  metrics,
  tasks,
  estimate: async (r): Promise<Estimate | null> => {
    const q = new URLSearchParams({
      task: r.task, rounds: String(r.rounds), min_nodes: String(r.minNodes), compression: r.compression,
      secagg: String(r.secagg), ...(r.specHash ? { spec_hash: r.specHash } : {}),
    })
    const e = await get(`/estimate?${q}`)
    if (e.basis === "none") return null
    return { seconds: e.total.seconds, bytesUp: e.total.bytes_up, providerUsd: e.total.provider_usd, customerUsd: e.total.customer_usd, samples: e.samples }
  },
  specs: async () => ((await get("/specs")).specs as J[]).map(toSpec),
  spec: async (hash) => toSpec(await get(`/specs/${hash}`)),
  joins: async () => ((await get("/joins")).joins as J[]).map((j) => ({
    id: j.id, site: j.site, residency: j.residency, contact: j.contact ?? "", fingerprint: j.fingerprint,
    status: j.status, requestedAgo: ago(j.requested_at),
  }) as JoinRequest),
  audit: async () => ((await get("/audit")).entries as J[]).map((e) => ({
    time: e.time, user: e.user ?? (e.token_id ? `token ${e.token_id}` : "system"), method: e.method, path: e.path, status: e.status,
  }) as AuditEntry),

  startRun: async (r) => {
    const body: J = {
      name: r.name, task: r.task, rounds: r.rounds, min_nodes: r.minNodes, compression: r.compression,
      wait_for_sites: r.waitForSites, queue_if_busy: true, secagg: r.secagg,
      dp: r.dp !== "none", ...(r.dp !== "none" ? { dp_mode: r.dp, dp_noise_multiplier: r.noiseMultiplier, dp_max_epsilon: r.maxEpsilon } : {}),
      ...(r.task === "model-spec" ? { spec_hash: r.specHash, dataset: r.dataset, head_only: false } : {}),
    }
    const d = await post("/runs", body)
    return { id: d.run, message: d.queued ? `Run ${r.name} queued: it starts when sites and the aggregator are free` : `Run ${r.name} started` }
  },
  stopRun: async (id) => {
    const d = await post(`/runs/${short(id)}/stop`)
    return d.stopped === "dequeued" ? `Run ${short(id)} taken off the queue` : `Run ${short(id)} stopped. Its checkpoint is kept.`
  },
  site2: async (action) => {
    await post("/operations/site2", { action, confirm: "site2" })
    return action === "stop" ? "Deallocation requested. The controller acts within a minute." : "Start requested. The site joins in a few minutes."
  },
  submitSpec: async (json) => {
    let spec: unknown
    try { spec = JSON.parse(json) } catch { throw new Error("That is not valid JSON.") }
    const d = await post("/specs", { spec })
    return d.existing ? `${d.name} was already submitted` : `${d.name} submitted for review`
  },
  decideSpec: async (hash, decision) => {
    const d = await post(`/specs/${hash}/${decision}`)
    return `${d.name ?? "Model"} ${decision === "approve" ? "approved" : "rejected"}`
  },
  // An operator adds a site on its owner's behalf: the owner sends the public key that
  // `site_cli init` printed, and the fingerprint is checked with them before approving.
  addSite: async (j) => {
    const d = await post("/joins", { site: j.site, public_key: j.publicKey, residency: j.residency, contact: j.contact })
    return { id: d.id, site: d.site, fingerprint: d.fingerprint }
  },
  decideJoin: async (id, decision) => {
    const d = await post(`/joins/${id}/${decision}`)
    return { message: `${d.site} ${decision === "approve" ? "approved" : "rejected"}`, kit: d.kit }
  },
  removeSite: async (name) => {
    await post(`/sites/${name}/remove`)
    return `${name} removed: its key can no longer connect. Also remove its machine, fedfleet-${name}, in Tailscale's admin console (Machines).`
  },
}
