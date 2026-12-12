import { Link } from "react-router-dom"

import { BudgetGauge, RoundsChart } from "@/components/charts"
import { FederationView } from "@/components/federation-view"
import { Loading, money, StateBadge } from "@/components/bits"
import { PageHeader, Section } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, isOperator, runLink, useMe, type RunSummary } from "@/lib/api"
import { useData } from "@/lib/use-data"

export function OverviewPage() {
  const { data: o, error } = useData(api.overview, 5000, [], "overview")
  const me = useMe()
  const online = o?.sites.filter((s) => s.status === "online").length ?? 0
  const shown = o?.live ?? o?.latest ?? null
  return (
    <>
      <PageHeader title="Overview"
        description={o ? `${online} of ${o.sites.length} sites online.${o.live ? ` Latest round ${o.updatedSecondsAgo} s ago.` : ""}` : " "}>
        {isOperator(me) && <Button asChild><Link to="/new">New run</Link></Button>}
      </PageHeader>
      {!o ? <Loading error={error} /> : (
        <>
          {o.alerts?.filter((a) => a.state === "firing").map((a) => (
            <p key={a.name} className="mb-8 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-amber-50 px-3 py-2 text-[13.5px] text-amber-950">
              <span className="size-1.5 rounded-full bg-warning" aria-hidden="true" />
              <span>{a.summary}</span>
              <Link to="/metrics" className="ml-auto text-amber-900 underline underline-offset-4">All alerts</Link>
            </p>
          ))}
          <FederationView aggregator={o.aggregator} sites={o.sites} live={o.live} rounds={o.live ? o.rounds : []} />
          <Section>
            <div className="grid gap-12 lg:grid-cols-[minmax(0,1fr)_240px]">
              {shown && o.rounds.length > 0 ? (
                <RoundsChart rounds={o.rounds} title={`${o.live ? "Run" : "Latest run"} ${shown.run}`}
                  description="Accuracy on the aggregator's test set after each round" />
              ) : <p className="text-[14px] text-muted-foreground">No rounds yet. Start a run to see its accuracy here.</p>}
              {o.azure && (
                <div className="grid content-start gap-4">
                  <div className="grid gap-0.5">
                    <span className="text-[14px] font-medium">Azure site today</span>
                    <span className="text-[12.5px] text-muted-foreground">Started when a run needs it, stopped when idle</span>
                  </div>
                  <BudgetGauge used={o.azure.minutesToday} budget={o.azure.budgetMinutes} unit="minutes" />
                  <p className="text-[13px] text-muted-foreground">
                    {o.azure.power === "running" ? "Running now" : o.azure.power === "deallocated" ? "Off" : o.azure.power}
                    {o.azure.usdPerHour != null && `, $${o.azure.usdPerHour} an hour at list price`}
                  </p>
                </div>
              )}
            </div>
          </Section>
          <Section title="Recent runs" description="Costs are list prices, before free tiers."
            actions={<Button asChild variant="ghost" size="sm"><Link to="/runs">All runs</Link></Button>}>
            {o.runs.length ? <RunsTable runs={o.runs.slice(0, 5)} /> : <p className="text-[14px] text-muted-foreground">No runs yet.</p>}
          </Section>
        </>
      )}
    </>
  )
}

export function RunsTable({ runs }: { runs: RunSummary[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Run</TableHead><TableHead>What it trains</TableHead><TableHead>Privacy</TableHead>
          <TableHead className="text-right">Rounds</TableHead><TableHead className="text-right">Accuracy</TableHead>
          <TableHead className="text-right">ε</TableHead><TableHead className="text-right">Cost</TableHead><TableHead>State</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {runs.map((r) => (
          <TableRow key={r.id}>
            <TableCell className="font-medium"><Link to={runLink(r.id)} className="hover:text-primary">{r.run}</Link></TableCell>
            <TableCell>{r.taskTitle}</TableCell>
            <TableCell className="text-muted-foreground">{r.privacy}</TableCell>
            <TableCell className="num text-right">{r.rounds}{r.targetRounds ? ` / ${r.targetRounds}` : ""}</TableCell>
            <TableCell className="num text-right">{r.accuracy?.toFixed(4) ?? "—"}</TableCell>
            <TableCell className="num text-right">{r.epsilon?.toLocaleString("en-US", { maximumFractionDigits: 2 }) ?? "—"}</TableCell>
            <TableCell className="num text-right">{money(r.costUsd)}</TableCell>
            <TableCell><StateBadge state={r.state} /></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
