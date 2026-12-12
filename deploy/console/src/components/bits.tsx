import { Skeleton } from "@/components/ui/skeleton"

// Status as a small dot and a word; colour only where it means something.
function Dot({ tone }: { tone: "accent" | "ok" | "warn" | "bad" | "muted" | "hollow" }) {
  const cls = {
    accent: "bg-primary", ok: "bg-ok", warn: "bg-warning", bad: "bg-destructive",
    muted: "bg-chart-3", hollow: "border border-muted-foreground",
  }[tone]
  return <span className={`inline-block size-1.5 shrink-0 rounded-full ${cls}`} aria-hidden="true" />
}

export function Status({ tone, children }: { tone: Parameters<typeof Dot>[0]["tone"]; children: React.ReactNode }) {
  const text = tone === "bad" ? "text-destructive" : tone === "warn" ? "text-warning" : tone === "muted" || tone === "hollow" ? "text-muted-foreground" : "text-foreground"
  return <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-[13px] ${text}`}><Dot tone={tone} />{children}</span>
}

export function StateBadge({ state }: { state: string }) {
  const s = state.split(":")[0]
  if (s === "running" || s === "starting" || s === "pending") return <Status tone="accent">Running</Status>
  if (s === "queued") return <Status tone="hollow">Queued</Status>
  if (state.includes("failed")) return <Status tone="bad">Failed</Status>
  if (state.includes("stopped")) return <Status tone="hollow">Stopped</Status>
  // Ran on another aggregator (the migration drill) and was copied here: over, not stoppable here.
  if (state.includes("elsewhere")) return <Status tone="muted">Finished elsewhere</Status>
  if (s === "unknown") return <Status tone="hollow">Unknown</Status>
  return <Status tone="muted">Completed</Status>
}

export function SiteDot({ status }: { status: string }) {
  return <Dot tone={status === "online" ? "ok" : status === "offline" ? "muted" : "warn"} />
}

// Skeletons while loading; the API's reason if loading failed (signed out, aggregator down...).
export function Loading({ error }: { error?: string | null }) {
  if (error) return <p className="rounded-md bg-secondary px-4 py-3 text-[14px]">Could not load this page. {error}</p>
  return (
    <div className="flex flex-col gap-6">
      <Skeleton className="h-16 w-full" />
      <Skeleton className="h-64 w-full" />
    </div>
  )
}

export const money = (v: number | null | undefined) => (v == null ? "—" : `$${v.toFixed(5)}`)
