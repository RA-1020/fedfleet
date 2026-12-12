import { Download } from "lucide-react"
import * as React from "react"

import { Loading, SiteDot } from "@/components/bits"
import { PageHeader, Section } from "@/components/site-header"
import { Button } from "@/components/ui/button"
import {
  Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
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

// An operator adds a site on its owner's behalf. Step 1 checks the public key the owner sent;
// step 2 shows its fingerprint, to compare with the one the owner reads out from their own
// machine (python -m fedfleet.site_cli public-key). Only a match is approved: a key swapped on
// the way would give someone else the site's place.
function AddSite({ onKit, onChange }: { onKit: (site: string, kit: unknown) => void; onChange: () => void }) {
  const [open, setOpen] = React.useState(false)
  const [site, setSite] = React.useState("")
  const [residency, setResidency] = React.useState<"apac" | "eu">("apac")
  const [contact, setContact] = React.useState("")
  const [publicKey, setPublicKey] = React.useState("")
  const [checked, setChecked] = React.useState<{ id: string; fingerprint: string } | null>(null)
  const act = useAction()
  const nameOk = /^[a-z0-9][a-z0-9-]{1,30}$/.test(site)
  const reset = () => { setSite(""); setContact(""); setPublicKey(""); setChecked(null); setResidency("apac") }
  return (
    <Dialog open={open} onOpenChange={(v) => { setOpen(v); if (!v) reset() }}>
      <DialogTrigger asChild><Button>Add a site</Button></DialogTrigger>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{checked ? `Confirm ${site}'s key` : "Add a site"}</DialogTitle>
          <DialogDescription>
            {checked
              ? "Ask the site's owner to run python -m fedfleet.site_cli public-key on their machine and read out the fingerprint. Approve only if every character matches."
              : "The site's owner runs python -m fedfleet.site_cli init --name <site> on their own machine and sends you the public key it prints. Its private key never leaves that machine."}
          </DialogDescription>
        </DialogHeader>
        {checked ? (
          <div className="grid gap-2">
            <span className="text-[13px] text-muted-foreground">Fingerprint of the key you were sent</span>
            <code className="rounded-md bg-secondary px-3 py-2.5 font-mono text-[13px] break-all">{checked.fingerprint}</code>
          </div>
        ) : (
          <div className="grid gap-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="grid gap-1.5">
                <Label htmlFor="as-name" className="text-[13px] font-normal text-muted-foreground">Site name</Label>
                <Input id="as-name" value={site} onChange={(e) => setSite(e.target.value.toLowerCase())} placeholder="hospital-a" aria-invalid={site !== "" && !nameOk} />
              </div>
              <div className="grid gap-1.5">
                <Label className="text-[13px] font-normal text-muted-foreground">Data stays in</Label>
                <Select value={residency} onValueChange={(v) => setResidency(v as "apac" | "eu")}>
                  <SelectTrigger className="w-full" aria-label="Data stays in"><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value="apac">Asia-Pacific</SelectItem><SelectItem value="eu">Europe</SelectItem></SelectContent>
                </Select>
              </div>
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="as-contact" className="text-[13px] font-normal text-muted-foreground">Who runs it</Label>
              <Input id="as-contact" value={contact} maxLength={80} onChange={(e) => setContact(e.target.value)} placeholder="IT team, hospital-a" />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="as-key" className="text-[13px] font-normal text-muted-foreground">Public key</Label>
              <Textarea id="as-key" value={publicKey} onChange={(e) => setPublicKey(e.target.value)} spellCheck={false}
                className="min-h-24 font-mono text-[12.5px]" placeholder="ecdsa-sha2-nistp384 AAAA…" />
            </div>
          </div>
        )}
        <DialogFooter>
          {checked ? (
            <>
              <Button variant="outline" onClick={() => { setOpen(false); reset(); onChange() }}>Leave it waiting</Button>
              <Button disabled={act.busy} onClick={() => act.run(() => api.decideJoin(checked.id, "approve"), (r) => {
                if (r.kit) onKit(site, r.kit)
                setOpen(false); reset(); onChange()
              })}>Fingerprints match: approve</Button>
            </>
          ) : (
            <>
              <DialogClose asChild><Button variant="outline">Cancel</Button></DialogClose>
              <Button disabled={!nameOk || !publicKey.trim() || act.busy}
                onClick={() => act.run(() => api.addSite({ site, publicKey: publicKey.trim(), residency, contact }), (r) => setChecked(r), () => "")}>
                Check the key
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function SitesPage() {
  const { data: o, error, reload: reloadSites } = useData(api.overview, 5000, [], "overview")
  const { data: joins, reload } = useData(api.joins, 15000, [], "joins")
  const me = useMe()
  const act = useAction()
  const [kit, setKit] = React.useState<{ site: string; kit: unknown } | null>(null)
  const pending = joins?.filter((j) => j.status === "pending") ?? []
  const operator = isOperator(me)
  return (
    <>
      <PageHeader title="Sites" description="Where training happens. A site's data never leaves it; only model updates do.">
        {operator && <AddSite onKit={(site, k) => setKit({ site, kit: k })} onChange={() => { reload(); reloadSites() }} />}
      </PageHeader>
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
          {[["Ask to join", "site_cli init --name hospital-a", "Send the public key it prints to a FedFleet operator, who adds the site and checks its fingerprint with you."],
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
