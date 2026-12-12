import * as React from "react"

import { Loading, Status } from "@/components/bits"
import { PageHeader } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import {
  Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { api, isOperator, useMe, type SpecSummary } from "@/lib/api"
import { useAction, useData } from "@/lib/use-data"

const example = `{"name": "xray-cnn", "input": [1, 64, 64], "classes": ["normal", "pneumonia"],
 "layers": [{"type": "conv2d", "out": 16, "padding": 1}, {"type": "relu"},
            {"type": "maxpool2d"}, {"type": "flatten"}, {"type": "linear", "out": 2}]}`

function SpecStatus({ s }: { s: SpecSummary["status"] }) {
  if (s === "approved") return <Status tone="ok">Approved</Status>
  if (s === "rejected") return <Status tone="bad">Rejected</Status>
  return <Status tone="warn">Waiting for review</Status>
}

export function ModelsPage() {
  const { data: specs, error, reload } = useData(api.specs, 15000, [], "specs")
  const me = useMe()
  const act = useAction()
  const [sel, setSel] = React.useState(0)
  const [draft, setDraft] = React.useState(example)
  const [open, setOpen] = React.useState(false)
  const s = specs?.[Math.min(sel, (specs?.length ?? 1) - 1)]
  // The layer table comes with the full description, loaded when a model is selected.
  const { data: detail } = useData(() => (s ? api.spec(s.hash) : Promise.resolve(null)), undefined, [s?.hash])
  const layers = detail?.hash === s?.hash ? detail?.layers ?? null : null
  return (
    <>
      <PageHeader title="Models" description="Models described as standard layers. Approving one here lets runs use it; each site still approves it on its own machine before it touches that site's data.">
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild><Button>Submit a model</Button></DialogTrigger>
          <DialogContent className="sm:max-w-2xl">
            <DialogHeader>
              <DialogTitle>Submit a model</DialogTitle>
              <DialogDescription>
                Describe the model as a list of standard layers. FedFleet builds it with its own code, so nothing you send is run.
                Up to 32 layers and 5,000,000 parameters.
              </DialogDescription>
            </DialogHeader>
            <Textarea value={draft} onChange={(e) => setDraft(e.target.value)} className="min-h-40 font-mono text-[13px]" aria-label="Model description (JSON)" spellCheck={false} />
            <DialogFooter>
              <DialogClose asChild><Button variant="outline">Cancel</Button></DialogClose>
              <Button disabled={act.busy} onClick={() => act.run(() => api.submitSpec(draft), () => { setOpen(false); setSel(0); reload() })}>
                {act.busy ? "Submitting…" : "Submit model"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </PageHeader>
      {!specs ? <Loading error={error} /> : !s ? <p className="border-t pt-6 text-[14px] text-muted-foreground">No models yet. Submit one to describe it as standard layers.</p> : (
        <div className="grid items-start gap-12 border-t pt-6 lg:grid-cols-[minmax(0,1fr)_380px]">
          <Table>
            <TableHeader><TableRow>
              <TableHead>Model</TableHead><TableHead>Fingerprint</TableHead><TableHead className="text-right">Parameters</TableHead>
              <TableHead>Submitted by</TableHead><TableHead>Status</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {specs.map((x, i) => (
                <TableRow key={x.hash} data-state={i === sel ? "selected" : undefined} className="cursor-pointer" onClick={() => setSel(i)}>
                  <TableCell className="font-medium"><button type="button" className="text-left" onClick={() => setSel(i)}>{x.name}</button></TableCell>
                  <TableCell className="num text-muted-foreground">{x.hash.slice(0, 12)}</TableCell>
                  <TableCell className="num text-right">{x.params.toLocaleString("en-US")}</TableCell>
                  <TableCell>{x.submittedBy}</TableCell>
                  <TableCell><SpecStatus s={x.status} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <article className="grid gap-6 lg:border-l lg:pl-10">
            <div className="grid gap-1.5">
              <h2 className="text-[18px] font-medium tracking-tight">{s.name}</h2>
              <p className="text-[13px] text-muted-foreground">{s.input.length === 3 ? `${s.input.join(" × ")} images` : `${s.input[0]} features`}, classes {s.classes.join(" and ")}</p>
              <SpecStatus s={s.status} />
            </div>
            <dl className="grid grid-cols-2 gap-4">
              <div className="grid gap-0.5"><dt className="text-[12.5px] text-muted-foreground">Parameters</dt><dd className="num text-[16px] font-medium">{s.params.toLocaleString("en-US")}</dd></div>
              <div className="grid gap-0.5"><dt className="text-[12.5px] text-muted-foreground">Each site sends a round</dt><dd className="num text-[16px] font-medium">{s.updateBytes.toLocaleString("en-US")} B</dd></div>
            </dl>
            {!layers ? <Loading /> : <Table>
              <TableHeader><TableRow><TableHead>Layer</TableHead><TableHead>Output</TableHead><TableHead className="text-right">Parameters</TableHead></TableRow></TableHeader>
              <TableBody>
                {layers.map((l) => (
                  <TableRow key={l.layer}>
                    <TableCell className="py-2">{l.type}</TableCell>
                    <TableCell className="num py-2 text-muted-foreground">{l.outShape.join(" × ")}</TableCell>
                    <TableCell className="num py-2 text-right">{l.params.toLocaleString("en-US")}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>}
            <p className="text-[13px] leading-relaxed text-muted-foreground">
              Sites approve this exact description with <code className="font-mono text-[12.5px] text-foreground">site_cli approve</code>. A site that has not refuses, and the run log says why.
            </p>
            {s.status === "submitted" && isOperator(me) && (
              <div className="flex flex-wrap gap-2">
                <Button disabled={act.busy} onClick={() => act.run(() => api.decideSpec(s.hash, "approve"), reload)}>Approve</Button>
                <Button variant="outline" disabled={act.busy} onClick={() => act.run(() => api.decideSpec(s.hash, "reject"), reload)}>Reject</Button>
              </div>
            )}
          </article>
        </div>
      )}
    </>
  )
}
