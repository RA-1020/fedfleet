import { Link, useParams } from "react-router-dom"

import { RoundsChart } from "@/components/charts"
import { Loading, money, StateBadge } from "@/components/bits"
import { PageHeader, Section, Stats } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import {
  Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, isOperator, shortName, useMe } from "@/lib/api"
import { useAction, useData } from "@/lib/use-data"
import { RunsTable } from "./overview"

export function RunsPage() {
  const { data: o, error } = useData(api.overview, 5000, [], "overview")
  const me = useMe()
  return (
    <>
      <PageHeader title="Runs" description="Every training run, newest first. Select one for its rounds.">
        {isOperator(me) && <Button asChild><Link to="/new">New run</Link></Button>}
      </PageHeader>
      {!o ? <Loading error={error} /> : <RunsTable runs={o.runs} />}
    </>
  )
}

export function RunPage() {
  const { name: id = "" } = useParams()
  const name = shortName(id)
  const { data, error, reload } = useData(() => api.run(id), 5000, [], `run:${id}`)
  const me = useMe()
  const stop = useAction()
  const r = data?.run, rounds = data?.rounds ?? []
  const sent = rounds.reduce((s, x) => s + x.bytesUp, 0)
  return (
    <>
      <PageHeader title={`Run ${name}`}
        description={r ? <span className="flex flex-wrap items-center gap-x-3 gap-y-1"><StateBadge state={r.state} /><span>{r.taskTitle}, {r.mode}, {r.privacy === "None" ? "no DP" : r.privacy}, {r.compression === "none" ? "no compression" : `${r.compression} compression`}</span></span> : " "}>
        {r?.stoppable && isOperator(me) && (
          <Dialog>
            <DialogTrigger asChild><Button variant="outline">Stop run</Button></DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Stop run {name}?</DialogTitle>
                <DialogDescription>
                  The round in progress is abandoned. The checkpoint of the last finished round stays, so the run can be resumed later.
                </DialogDescription>
              </DialogHeader>
              <DialogFooter>
                <DialogClose asChild><Button variant="outline">Keep running</Button></DialogClose>
                <DialogClose asChild><Button variant="destructive" disabled={stop.busy} onClick={() => stop.run(() => api.stopRun(id), reload)}>Stop run</Button></DialogClose>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        )}
      </PageHeader>
      {!data ? <Loading error={error} /> : !r ? <Loading error={`No run called ${name}.`} /> : (
        <>
          <Stats items={[
            { label: "Accuracy", value: r.accuracy?.toFixed(4) ?? "—", note: "Latest round" },
            { label: "Rounds", value: `${r.rounds} of ${r.targetRounds ?? "?"}`, note: "Finished so far" },
            { label: "Sent by the sites", value: sent >= 1e6 ? `${(sent / 1e6).toFixed(2)} MB` : `${(sent / 1e3).toFixed(1)} kB`, note: "Model updates, never data" },
            { label: "Cost so far", value: money(r.costUsd), note: "List prices" },
          ]} />
          <Section>
            <RoundsChart rounds={rounds} title="By round" description="Accuracy after each round, or the data the sites sent" />
          </Section>
          <Section title="Rounds">
            <Table className="text-[13.5px]">
              <TableHeader><TableRow className="hover:bg-transparent">
                <TableHead className="h-9 pl-0 font-normal text-muted-foreground">Round</TableHead>
                <TableHead className="h-9 font-normal text-muted-foreground">Sites replied</TableHead>
                <TableHead className="h-9 text-right font-normal text-muted-foreground">Accuracy</TableHead>
                <TableHead className="h-9 text-right font-normal text-muted-foreground">Sent up</TableHead>
                <TableHead className="h-9 text-right font-normal text-muted-foreground">Time</TableHead>
                <TableHead className="h-9 pr-0 font-normal text-muted-foreground">Note</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {rounds.map((x) => (
                  <TableRow key={x.round}>
                    <TableCell className="num py-3 pl-0">{x.round}</TableCell>
                    <TableCell className="num">{x.replied} of {x.asked}</TableCell>
                    <TableCell className="num text-right">{x.accuracy?.toFixed(4) ?? "—"}</TableCell>
                    <TableCell className="num text-right">{x.bytesUp >= 1e6 ? `${(x.bytesUp / 1e6).toFixed(2)} MB` : `${(x.bytesUp / 1e3).toFixed(1)} kB`}</TableCell>
                    <TableCell className="num text-right">{x.seconds?.toFixed(1) ?? "—"} s</TableCell>
                    <TableCell className="pr-0 text-muted-foreground">{x.note ?? ""}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Section>
        </>
      )}
    </>
  )
}
