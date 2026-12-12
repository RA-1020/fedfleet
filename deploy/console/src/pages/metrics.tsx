import * as React from "react"

import { MetricCard } from "@/components/charts"
import { Loading } from "@/components/bits"
import { PageHeader, Section, Stats } from "@/components/site-header"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { api } from "@/lib/api"
import { useData } from "@/lib/use-data"

// Colour follows what is measured, the same on every chart: blue accuracy, aqua data sent, violet time,
// orange cost, magenta privacy, red for sites missing. Sites keep one colour each wherever they appear,
// in a validated order; past five, sites share the last colour and the legend tells them apart.
const BLUE = "var(--chart-1)", AQUA = "var(--chart-2)", RED = "var(--chart-4)"
const ORANGE = "var(--series-orange)", VIOLET = "var(--series-violet)", MAGENTA = "var(--series-magenta)"
const SITE_COLOURS = [BLUE, ORANGE, AQUA, VIOLET, MAGENTA]

const usd = (v: number) => `$${v.toFixed(5)}`
// "FedFleetClusterCertExpiring" -> "Cluster cert expiring"
const words = (name: string) => {
  const w = name.replace(/^FedFleet/, "").replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase()
  return w.charAt(0).toUpperCase() + w.slice(1)
}

export function MetricsPage() {
  const { data: o, error } = useData(api.overview, 10000, [], "overview")
  const [chosen, setChosen] = React.useState<string | null>(null)
  const runId = chosen ?? o?.live?.id ?? o?.latest?.id ?? null
  const { data: m, error: mError } = useData(() => (runId ? api.metrics(runId) : Promise.resolve(null)), 10000, [], `metrics:${runId}`)
  const firing = o?.alerts?.filter((a) => a.state !== "ok") ?? []
  const quiet = o?.alerts?.filter((a) => a.state === "ok") ?? []
  const rows = m?.rows ?? []
  const last = rows.at(-1)
  const run = o?.runs.find((r) => r.id === runId)
  const siteSeries = (prefix: string) => (m?.sites ?? []).map((s, i) => ({ key: `${prefix}:${s}`, label: s, color: SITE_COLOURS[Math.min(i, SITE_COLOURS.length - 1)] }))
  return (
    <>
      <PageHeader title="Metrics" description="Every round of a run, from the same records Prometheus collects. Alerts also go to Telegram.">
        {o && o.runs.length > 0 && runId && (
          <Select value={runId} onValueChange={setChosen}>
            <SelectTrigger className="w-52" aria-label="Run"><SelectValue /></SelectTrigger>
            <SelectContent>{o.runs.filter((r) => r.rounds > 0).map((r) => <SelectItem key={r.id} value={r.id}>Run {r.run}</SelectItem>)}</SelectContent>
          </Select>
        )}
      </PageHeader>
      {!o ? <Loading error={error} /> : (
        <>
          {last && run && (
            <Stats items={[
              { label: "Round", value: String(last.round), note: `of run ${run.run}` },
              { label: "Sites replied", value: last.replied != null ? `${last.replied} of ${last.replied + (last.missing ?? 0)}` : "—", note: "Latest round" },
              { label: "Accuracy", value: last.accuracy?.toFixed(4) ?? "—", note: "Latest round" },
              { label: "Run cost so far", value: last.cumulative != null ? usd(last.cumulative) : "—", note: "List prices" },
              { label: "ε spent", value: m?.dp && last.epsilon != null ? last.epsilon.toFixed(2) : "None", note: m?.dp ? (m.epsilonLimit ? `Limit ${m.epsilonLimit}` : "No limit set") : "No DP in this run" },
            ]} />
          )}
          <Section title="Alerts" description={o.alerts ? `${firing.length} of ${o.alerts.length} rules firing.` : "Prometheus cannot be reached, so alert state is unknown."}>
            {firing.length > 0 && (
              <ul className="grid">
                {firing.map((a) => (
                  <li key={a.name} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 border-b py-2.5 text-[13.5px] first:pt-0">
                    <span className={`size-1.5 shrink-0 translate-y-[-2px] rounded-full ${a.state === "firing" ? "bg-warning" : "bg-chart-3"}`} aria-hidden="true" />
                    <span className="font-medium">{a.summary}</span>
                    <span className="text-[12.5px] text-muted-foreground">{a.name}{a.state === "pending" ? ", about to fire" : ""}</span>
                  </li>
                ))}
              </ul>
            )}
            {quiet.length > 0 && (
              <details className="group pt-3 text-[13px]">
                <summary className="cursor-pointer list-none text-muted-foreground hover:text-foreground">
                  <span className="mr-1.5 inline-block transition-transform group-open:rotate-90" aria-hidden="true">›</span>
                  {quiet.length} rules quiet
                </summary>
                <ul className="grid gap-x-10 gap-y-2 pt-4 text-muted-foreground sm:grid-cols-2 lg:grid-cols-3">
                  {quiet.map((a) => (
                    <li key={a.name} className="flex items-center gap-2">
                      <span className="size-1.5 shrink-0 rounded-full bg-ok" aria-hidden="true" />
                      {words(a.name)}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </Section>
          {!runId ? <Section><p className="text-[14px] text-muted-foreground">No runs yet. Charts appear after a run's first round.</p></Section>
            : !m ? <Section><Loading error={mError} /></Section> : (
            <>
              <Section title="Training">
                <div className="grid gap-x-12 gap-y-12 lg:grid-cols-2">
                  <MetricCard title="Accuracy" description="Aggregator test set, by round" kind="line" data={rows} syncId="rounds"
                    series={[{ key: "accuracy", label: "Accuracy", color: BLUE }]} yDomain={["auto", "auto"]}
                    yFormat={(v) => v.toFixed(2)} valueFormat={(v) => v.toFixed(4)} yWidth={40} />
                  <MetricCard title="Sites per round" description="Replied, and missing" kind="stacked" data={rows} syncId="rounds"
                    series={[{ key: "replied", label: "Replied", color: AQUA }, { key: "missing", label: "Missing", color: RED }]} integer yWidth={28} />
                  <MetricCard title="Data sent per round" description="Model updates from all sites" kind="bar" data={rows} syncId="rounds"
                    series={[{ key: "bytesUp", label: "Sent", color: AQUA }]}
                    yFormat={(v) => (v >= 1e6 ? `${(v / 1e6).toFixed(1)} MB` : `${Math.round(v / 1e3)} kB`)} yWidth={56} />
                  <MetricCard title="Round time" description="The first round includes start-up" kind="line" data={rows} syncId="rounds"
                    series={[{ key: "seconds", label: "Round time", color: VIOLET }]} yFormat={(v) => `${v.toFixed(0)} s`} valueFormat={(v) => `${v.toFixed(1)} s`} yWidth={40} />
                  <MetricCard title="Site training time" description="Each site, by round" kind="line" data={rows} syncId="rounds"
                    series={siteSeries("train")} yFormat={(v) => `${v.toFixed(0)} s`} valueFormat={(v) => `${v.toFixed(1)} s`} yWidth={40} />
                  <MetricCard title="Site turnaround" description="Instruction sent to reply received, each site" kind="line" data={rows} syncId="rounds"
                    series={siteSeries("turn")} yFormat={(v) => `${v.toFixed(0)} s`} valueFormat={(v) => `${v.toFixed(1)} s`} yWidth={40} />
                </div>
              </Section>
              <Section title="Cost">
                <div className="grid gap-x-12 gap-y-12 lg:grid-cols-2">
                  <MetricCard title="Cost per round" description="List prices, before free tiers" kind="stacked" data={rows} syncId="rounds"
                    series={[{ key: "provider", label: "Provider", color: BLUE }, { key: "customer", label: "Customer", color: ORANGE }]} yFormat={usd} yWidth={68} />
                  <MetricCard title="Cumulative cost" description="This run so far" kind="line" data={rows} syncId="rounds"
                    series={[{ key: "cumulative", label: "Cost", color: ORANGE }]} yFormat={usd} yWidth={68} />
                </div>
              </Section>
              {m.dp ? (
                <Section title="Privacy" description="Differential privacy spent by this run.">
                  <div className="grid gap-x-12 gap-y-12 lg:grid-cols-2">
                    <MetricCard title="Privacy spent (ε)" description={m.epsilonLimit ? `Stops before ε ${m.epsilonLimit}` : "No limit set"} kind="line" data={rows} syncId="rounds"
                      series={[{ key: "epsilon", label: "ε", color: MAGENTA }]} yFormat={(v) => v.toFixed(1)} valueFormat={(v) => v.toFixed(2)} yWidth={40}
                      reference={m.epsilonLimit ? { y: m.epsilonLimit, label: `limit ${m.epsilonLimit}` } : null} />
                    <MetricCard title="Sites clipped per round" description="Updates that hit the clipping bound" kind="bar" data={rows} syncId="rounds"
                      series={[{ key: "clipped", label: "Clipped", color: MAGENTA }]} integer yWidth={28} />
                  </div>
                </Section>
              ) : (
                <Section title="Privacy"><p className="text-[14px] text-muted-foreground">This run has no differential privacy. Pick a DP run above to see ε and clipping.</p></Section>
              )}
            </>
          )}
        </>
      )}
    </>
  )
}
