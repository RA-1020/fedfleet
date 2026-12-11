import { Download } from "lucide-react"
import * as React from "react"

import { Loading, SiteDot } from "@/components/bits"
import { PageHeader, Section } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import {
  Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, isOperator, useMe } from "@/lib/api"
import { useAction, useData } from "@/lib/use-data"

const region = (r: string | null) => (r === "apac" ? "Asia-Pacific" : r === "eu" ? "Europe" : "—")

// The startup kit is shown once: save it as kit.json for the site's owner.
function saveKit(site: string, kit: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(kit, null, 2)], { type: "application/json" }))
  const a = Object.assign(document.createElement("a"), { href: url, download: `${site}-kit.json` })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function SitesPage() {
  const { data: o, error, reload: reloadSites } = useData(api.overview, 5000)
  const { data: joins, reload } = useData(api.joins, 15000)
  const me = useMe()
  const act = useAction()
  const [kit, setKit] = React.useState<{ site: string; kit: unknown } | null>(null)
  const pending = joins?.filter((j) => j.status === "pending") ?? []
  const operator = isOperator(me)
  return (
    <>
      <PageHeader title="Sites" description="Where training happens. A site's data never leaves it; only model updates do." />
      {pending.length > 0 && (
        <Section title="Waiting for approval" description="Check each key fingerprint with the site's owner before approving.">
          <ul className="grid">
            {pending.map((j) => (
              <li key={j.id} className="flex flex-wrap items-center gap-x-8 gap-y-3 border-b py-4 first:pt-0 last:border-b-0">
                <div className="grid min-w-[200px] gap-0.5">
                  <span className="text-[14px] font-medium">{j.site}</span>
                  <span className="text-[13px] text-muted-foreground">Asked {j.requestedAgo}. Data stays in {region(j.residency)}. {j.contact}</span>
                </div>
                <code className="font-mono text-[12.5px] text-muted-foreground">{j.fingerprint}</code>
                {operator && (
                  <div className="ml-auto flex gap-2">
                    <Button variant="outline" disabled={act.busy} onClick={() => act.run(() => api.decideJoin(j.id, "reject"), reload)}>Reject</Button>
                    <Button disabled={act.busy} onClick={() => act.run(() => api.decideJoin(j.id, "approve"), (r) => { if (r.kit) setKit({ site: j.site, kit: r.kit }); reload(); reloadSites() })}>Approve</Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Dialog open={kit !== null} onOpenChange={(v) => !v && setKit(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Startup kit for {kit?.site}</DialogTitle>
            <DialogDescription>
              Shown once and never stored. It holds the aggregator's address and certificate and a one-time network key
              that works for an hour and reaches the site port only. Save it and send it to the site's owner.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose asChild><Button onClick={() => kit && saveKit(kit.site, kit.kit)}><Download />Save kit.json</Button></DialogClose>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Section title="All sites">
        {!o ? <Loading error={error} /> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>Site</TableHead><TableHead>Machine</TableHead><TableHead>Data stays in</TableHead>
              <TableHead>Status</TableHead><TableHead>Since</TableHead><TableHead><span className="sr-only">Actions</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {o.sites.map((s) => (
                <TableRow key={s.nodeId ?? s.name}>
                  <TableCell className="font-medium">{s.name}{s.joined && <span className="ml-2 font-normal text-muted-foreground">joined</span>}</TableCell>
                  <TableCell>{s.machine}</TableCell>
                  <TableCell>{region(s.residency)}</TableCell>
                  <TableCell><span className="flex items-center gap-2"><SiteDot status={s.status} />{s.status}</span></TableCell>
                  <TableCell className="text-muted-foreground">{s.since}</TableCell>
                  <TableCell className="text-right">{s.joined && operator && (
                    <Dialog>
                      <DialogTrigger asChild><Button variant="ghost" size="sm" className="text-destructive">Remove</Button></DialogTrigger>
                      <DialogContent>
                        <DialogHeader>
                          <DialogTitle>Remove {s.name}?</DialogTitle>
                          <DialogDescription>Its key is unregistered, so it can no longer connect. To come back it asks to join again.</DialogDescription>
                        </DialogHeader>
                        <DialogFooter>
                          <DialogClose asChild><Button variant="outline">Keep it</Button></DialogClose>
                          <DialogClose asChild><Button variant="destructive" onClick={() => act.run(() => api.removeSite(s.name), reloadSites)}>Remove site</Button></DialogClose>
                        </DialogFooter>
                      </DialogContent>
                    </Dialog>
                  )}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
      <Section title="How a new site joins" description="Three steps on the site's own machine. Its private key is made there and never leaves it.">
        <ol className="grid gap-8 md:grid-cols-3">
          {[["Ask to join", "site_cli init --name hospital-a", "Paste the public key it prints into the join form."],
            ["Set up from the kit", "site_cli setup --kit kit.json", "Then run the two commands it prints."],
            ["Add data, approve models", "site_cli add-dataset", "Then site_cli approve, and optionally site_cli privacy for a privacy floor."]].map(([t, c, d], i) => (
            <li key={t} className="grid content-start gap-2">
              <span className="text-[14px] font-medium"><span className="num mr-2 text-muted-foreground">{i + 1}</span>{t}</span>
              <code className="w-fit rounded bg-secondary px-2 py-1 font-mono text-[12.5px]">{c}</code>
              <span className="text-[13px] leading-relaxed text-muted-foreground">{d}</span>
            </li>
          ))}
        </ol>
      </Section>
    </>
  )
}
