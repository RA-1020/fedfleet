import * as React from "react"

import { BudgetGauge } from "@/components/charts"
import { Loading, Status } from "@/components/bits"
import { PageHeader, Section } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, isOperator, useMe } from "@/lib/api"
import { useAction, useData } from "@/lib/use-data"

function Answer({ code }: { code: number }) {
  if (code === 403) return <Status tone="bad">{code} not allowed</Status>
  if (code === 401) return <Status tone="bad">{code} not signed in</Status>
  if (code >= 400) return <Status tone="warn">{code} refused</Status>
  return <Status tone="muted">{code} done</Status>
}

// What each request in the audit log did, in words.
function describe(method: string, path: string) {
  const p = path.split("/").filter(Boolean)
  if (method !== "POST") return `${method} ${path}`
  if (path === "/runs") return "Start a run"
  if (p[0] === "runs" && p[2] === "stop") return `Stop run ${p[1]}`
  if (path === "/specs") return "Submit a model"
  if (p[0] === "specs") return `${p[2] === "approve" ? "Approve" : "Reject"} a model`
  if (path === "/joins") return "Ask to join"
  if (p[0] === "joins") return `${p[2] === "approve" ? "Approve" : "Reject"} a join request`
  if (p[0] === "sites") return `Remove site ${p[1]}`
  if (p[0] === "operations") return "Power the Azure site on or off"
  return `${method} ${path}`
}

const clock = (t: number) => {
  const d = new Date(t * 1000)
  const today = new Date().toDateString() === d.toDateString()
  return today ? d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
}

export function OperationsPage() {
  const { data: o, error, reload } = useData(api.overview, 5000, [], "overview")
  const me = useMe()
  const operator = isOperator(me)
  const { data: audit, error: auditError } = useData(() => (operator ? api.audit() : Promise.resolve(null)), 15000, [operator])
  const act = useAction()
  const [confirm, setConfirm] = React.useState("")
  const az = o?.azure
  const on = az?.power === "running" || az?.power === "starting"
  const services = Object.entries(o?.services ?? {})
  const running = services.filter(([, s]) => s === "active").length
  return (
    <>
      <PageHeader title="Operations" description="Cloud resources, health and who changed what. Changes here need the operator role." />
      {!o ? <Loading error={error} /> : (
        <Section className="pb-12">
          <div className="grid gap-12 lg:grid-cols-2">
            <div className="grid content-start gap-5">
              <div className="grid gap-0.5">
                <h2 className="flex items-center gap-3 text-[15px] font-medium">Azure site
                  {az && <Status tone={on ? "ok" : "hollow"}>{az.power === "running" ? "Running" : az.power === "deallocated" ? "Off" : az.power}</Status>}
                </h2>
                <p className="text-[13px] text-muted-foreground">site-2, a B2s VM{az?.usdPerHour != null ? ` at $${az.usdPerHour} an hour` : ""}. Started when a run needs it, stopped when idle.</p>
              </div>
              {!az ? <p className="text-[13px] text-muted-foreground">The elasticity controller has not reported yet.</p> : (
                <>
                  <BudgetGauge used={az.minutesToday} budget={az.budgetMinutes} unit="minutes today" />
                  {operator && (
                    <div className="grid gap-1.5 pt-2">
                      <Label htmlFor="confirm" className="text-[13px] font-normal text-muted-foreground">Type site2 to {on ? "deallocate" : "start"} it</Label>
                      <div className="flex gap-2">
                        <Input id="confirm" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="site2" autoComplete="off" />
                        <Button variant="outline" disabled={confirm !== "site2" || act.busy}
                          onClick={() => act.run(() => api.site2(on ? "stop" : "start"), () => { setConfirm(""); reload() })}>
                          {on ? "Deallocate" : "Start"}
                        </Button>
                      </div>
                      <p className="text-[12.5px] text-muted-foreground">
                        {on ? "Refused during a run, or while someone holds the VM with cloud_up.sh." : "Runs start it by themselves when they need a third site."}
                        {az.heldByPerson ? " Someone is holding it now." : ""}
                      </p>
                    </div>
                  )}
                </>
              )}
            </div>
            <div className="grid content-start gap-4">
              <div className="grid gap-0.5">
                <h2 className="text-[15px] font-medium">Aggregator services</h2>
                <p className="text-[13px] text-muted-foreground">{running} of {services.length} running on Oracle A1</p>
              </div>
              <ul className="grid sm:grid-cols-2 sm:gap-x-8">
                {services.map(([name, state]) => (
                  <li key={name} className="flex items-center justify-between border-b py-2 text-[13px]">
                    <span>{name}</span>
                    <Status tone={state === "active" ? "ok" : state === "unknown" ? "hollow" : "bad"}>{state === "active" ? "running" : state}</Status>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </Section>
      )}
      {operator && (
        <Section title="Audit log" description="The latest changes, with the person Cloudflare Access signed in. Reads are logged too, on the aggregator.">
          {!audit ? <Loading error={auditError} /> : audit.length === 0 ? <p className="text-[14px] text-muted-foreground">No changes yet.</p> : (
            <Table>
              <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Who</TableHead><TableHead>What</TableHead><TableHead>Answer</TableHead></TableRow></TableHeader>
              <TableBody>
                {audit.map((e, i) => (
                  <TableRow key={`${e.time}-${i}`}>
                    <TableCell className="num text-muted-foreground">{clock(e.time)}</TableCell>
                    <TableCell>{e.user}</TableCell>
                    <TableCell>{describe(e.method, e.path)}</TableCell>
                    <TableCell><Answer code={e.status} /></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>
      )}
    </>
  )
}
