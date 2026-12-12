import * as React from "react"
import { useNavigate } from "react-router-dom"

import { SiteDot } from "@/components/bits"
import { PageHeader } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { api, isOperator, runLink, useMe, type Estimate } from "@/lib/api"
import { useAction, useData } from "@/lib/use-data"

const compressions = [
  { id: "none", label: "None" },
  { id: "int8", label: "8-bit (int8)" },
  { id: "topk", label: "Top-k" },
]

// A form group: what it is on the left, the fields on the right.
function Group({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-5 border-t py-8 md:grid-cols-[200px_minmax(0,1fr)] md:gap-10">
      <div className="grid content-start gap-1">
        <h2 className="text-[14px] font-medium">{title}</h2>
        {description && <p className="text-[13px] leading-relaxed text-muted-foreground">{description}</p>}
      </div>
      <div className="grid gap-5">{children}</div>
    </div>
  )
}

function Option({ value, title, text }: { value: string; title: string; text: string }) {
  return (
    <Label htmlFor={`opt-${value}`} className="flex cursor-pointer items-start gap-3 py-2.5 font-normal">
      <RadioGroupItem value={value} id={`opt-${value}`} className="mt-0.5" />
      <span className="grid gap-0.5">
        <span className="text-[14px] font-medium">{title}</span>
        <span className="text-[13px] leading-relaxed text-muted-foreground">{text}</span>
      </span>
    </Label>
  )
}

function Field({ id, label, children }: { id?: string; label: string; children: React.ReactNode }) {
  return <div className="grid gap-1.5"><Label htmlFor={id} className="text-[13px] font-normal text-muted-foreground">{label}</Label>{children}</div>
}

export function NewRunPage() {
  const nav = useNavigate()
  const me = useMe()
  const { data: tasks } = useData(api.tasks, undefined, [], "tasks")
  const { data: specs } = useData(api.specs, undefined, [], "specs")
  const { data: o } = useData(api.overview, 10000, [], "overview")
  const approved = (specs ?? []).filter((x) => x.status === "approved")
  const [name, setName] = React.useState("run-1")
  const [task, setTask] = React.useState("radioml-vit")
  const [specHash, setSpecHash] = React.useState("")
  const [dataset, setDataset] = React.useState("")
  const [dp, setDp] = React.useState<"none" | "central" | "local">("none")
  const [rounds, setRounds] = React.useState(5)
  const [sites, setSites] = React.useState(3)
  const [comp, setComp] = React.useState("none")
  const [wait, setWait] = React.useState(true)
  const [secagg, setSecagg] = React.useState(false)
  const [noise, setNoise] = React.useState("1.0")
  const [eps, setEps] = React.useState("10")
  const [est, setEst] = React.useState<Estimate | null | "loading">("loading")
  const start = useAction()
  const spec = task === "model-spec"
  React.useEffect(() => {
    if (spec && !specHash && approved[0]) setSpecHash(approved[0].hash)
  }, [spec, specHash, approved])
  // The estimate follows the form, a moment after the last change.
  React.useEffect(() => {
    setEst("loading")
    const t = setTimeout(() => {
      api.estimate({ task, rounds, minNodes: sites, compression: comp, secagg, specHash: spec ? specHash : undefined })
        .then(setEst).catch(() => setEst(null))
    }, 400)
    return () => clearTimeout(t)
  }, [task, rounds, sites, comp, secagg, spec, specHash])
  const online = o?.sites.filter((x) => x.status === "online") ?? []
  const nameOk = /^[a-z0-9][a-z0-9-]{0,39}$/.test(name)
  const ready = nameOk && (!spec || (specHash && /^[A-Za-z0-9_-]{1,40}$/.test(dataset))) && (dp === "none" || Number(noise) > 0)
  const submit = () => start.run(() => api.startRun({
    name, task, rounds, minNodes: sites, compression: comp, waitForSites: wait, secagg: dp === "local" ? false : secagg,
    dp, noiseMultiplier: Number(noise), maxEpsilon: Number(eps) || 0, specHash: spec ? specHash : undefined, dataset: spec ? dataset : undefined,
  }), (r) => nav(runLink(r.id)))
  return (
    <>
      <PageHeader title="New run" description="Choose what to train, on how many sites, and how private it must be. Nothing starts until you select Start run." />
      <div className="grid items-start gap-12 xl:grid-cols-[minmax(0,1fr)_260px]">
        <div>
          <Group title="What to train">
            <RadioGroup value={task} onValueChange={setTask} className="gap-0">
              {(tasks ?? []).map((x) => <Option key={x.name} value={x.name} title={x.title} text={x.description} />)}
            </RadioGroup>
            {spec && (
              <div className="grid gap-5 sm:grid-cols-2">
                <Field label="Approved model">
                  {approved.length ? (
                    <Select value={specHash} onValueChange={setSpecHash}>
                      <SelectTrigger className="w-full" aria-label="Approved model"><SelectValue placeholder="Choose a model" /></SelectTrigger>
                      <SelectContent>{approved.map((x) => <SelectItem key={x.hash} value={x.hash}>{x.name}</SelectItem>)}</SelectContent>
                    </Select>
                  ) : <p className="text-[13px] text-muted-foreground">No approved models yet. Approve one on the Models page.</p>}
                </Field>
                <Field id="dataset" label="Dataset name at each site"><Input id="dataset" value={dataset} onChange={(e) => setDataset(e.target.value)} placeholder="xray" /></Field>
              </div>
            )}
          </Group>
          <Group title="Sites and rounds">
            <div className="grid gap-5 sm:grid-cols-3">
              <Field id="name" label="Run name">
                <Input id="name" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} aria-invalid={!nameOk} />
              </Field>
              <Field id="rounds" label="Rounds"><Input id="rounds" className="num" type="number" min={1} max={20} value={rounds} onChange={(e) => setRounds(Number(e.target.value) || 1)} /></Field>
              <Field id="sites" label="Sites each round"><Input id="sites" className="num" type="number" min={1} max={3} value={sites} onChange={(e) => setSites(Number(e.target.value) || 1)} /></Field>
            </div>
            <div className="grid gap-5 sm:grid-cols-3">
              <Field label="Compress updates">
                <Select value={comp} onValueChange={setComp}>
                  <SelectTrigger className="w-full" aria-label="Compress updates"><SelectValue /></SelectTrigger>
                  <SelectContent>{compressions.map((c) => <SelectItem key={c.id} value={c.id}>{c.label}</SelectItem>)}</SelectContent>
                </Select>
              </Field>
              <div className="flex items-start gap-3 sm:col-span-2 sm:self-end sm:pb-2">
                <Switch id="wait" checked={wait} onCheckedChange={setWait} className="mt-0.5" />
                <Label htmlFor="wait" className="text-[13.5px] leading-snug font-normal">If too few sites are online, start the Azure site and wait for it</Label>
              </div>
            </div>
          </Group>
          <Group title="Privacy" description="Differential privacy adds noise so no site's data can be read back from the model.">
            <RadioGroup value={dp} onValueChange={(v) => setDp(v as typeof dp)} className="gap-0">
              <Option value="none" title="None" text="Fastest, with no formal guarantee." />
              <Option value="central" title="Central" text="The aggregator adds the noise." />
              <Option value="local" title="Local" text="Each site adds its own noise, so sites need not trust the aggregator." />
            </RadioGroup>
            {dp !== "none" && (
              <div className="grid gap-5 sm:grid-cols-3">
                <Field id="z" label="Noise multiplier"><Input id="z" className="num" value={noise} onChange={(e) => setNoise(e.target.value)} /></Field>
                <Field id="eps" label="Stop before ε passes (0 for no limit)"><Input id="eps" className="num" value={eps} onChange={(e) => setEps(e.target.value)} /></Field>
                <div className="flex items-center gap-2.5 sm:self-end sm:pb-2.5">
                  <Checkbox id="secagg" disabled={dp === "local"} checked={secagg && dp !== "local"} onCheckedChange={(v) => setSecagg(v === true)} />
                  <Label htmlFor="secagg" className={`text-[13.5px] font-normal ${dp === "local" ? "text-muted-foreground" : ""}`}>
                    Secure aggregation{dp === "local" ? " (not with local)" : ""}
                  </Label>
                </div>
              </div>
            )}
          </Group>
        </div>
        <aside className="grid gap-8 border-t pt-8 xl:sticky xl:top-10">
          <div className="grid gap-4">
            <div className="grid gap-0.5">
              <h2 className="text-[14px] font-medium">Estimate</h2>
              <p className="text-[12.5px] text-muted-foreground">{est && est !== "loading" ? `Median of ${est.samples} earlier rounds like this one` : "From earlier rounds like this one"}</p>
            </div>
            {est === "loading" ? <p className="text-[13px] text-muted-foreground">Working it out…</p> : est === null ? (
              <p className="text-[13px] leading-relaxed text-muted-foreground">No earlier rounds like this one yet, so there is nothing to estimate from. The first run of a kind sets the estimate for the next.</p>
            ) : (
              <dl className="grid grid-cols-2 gap-x-4 gap-y-4">
                {[["Time", est.seconds >= 90 ? `${Math.floor(est.seconds / 60)} min ${Math.round(est.seconds % 60)} s` : `${Math.round(est.seconds)} s`],
                  ["Sent by sites", est.bytesUp >= 1e6 ? `${(est.bytesUp / 1e6).toFixed(2)} MB` : `${(est.bytesUp / 1e3).toFixed(1)} kB`],
                  ["Provider cost", `$${est.providerUsd.toFixed(5)}`], ["Customer cost", `$${est.customerUsd.toFixed(5)}`]].map(([k, v]) => (
                  <div key={k} className="grid gap-0.5"><dt className="text-[12.5px] text-muted-foreground">{k}</dt><dd className="num text-[16px] font-medium">{v}</dd></div>
                ))}
              </dl>
            )}
            <p className="text-[12px] text-muted-foreground">List prices before free tiers. Excludes DP and start-up time.</p>
          </div>
          <div className="grid gap-2 text-[13px]">
            <span className="flex items-center gap-2"><SiteDot status={online.length >= sites ? "online" : "refused"} />
              {online.length ? `${online.map((x) => x.name).join(", ")} online` : "No sites online"}</span>
            {online.length < sites && <span className="text-muted-foreground">{wait ? "The run waits for enough sites; the Azure site is started if needed." : `This run needs ${sites} sites and will be refused.`}</span>}
          </div>
          <div className="grid gap-2">
            <Button size="lg" onClick={submit} disabled={!ready || start.busy || !isOperator(me)}>{start.busy ? "Starting…" : "Start run"}</Button>
            {!isOperator(me) && me && <p className="text-center text-[12px] text-muted-foreground">Starting runs needs the operator role.</p>}
            <p className="text-center text-[12px] text-muted-foreground">If a run is in progress, this one waits for it.</p>
          </div>
        </aside>
      </div>
    </>
  )
}
