import * as React from "react"

import type { RoundPoint, RunSummary, Site } from "@/lib/api"

function useReducedMotion() {
  const [reduced, setReduced] = React.useState(false)
  React.useEffect(() => {
    const q = window.matchMedia("(prefers-reduced-motion: reduce)")
    setReduced(q.matches)
    const on = () => setReduced(q.matches)
    q.addEventListener("change", on)
    return () => q.removeEventListener("change", on)
  }, [])
  return reduced
}

const fmtBytes = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(2)} MB` : `${(n / 1e3).toFixed(1)} kB`)

// The federation as it is now: the aggregator, every site, and the latest round's updates on their
// way in. This is the console's one moving element; it stops when the system asks for reduced motion.
export function FederationView({ aggregator, sites, live, rounds }: {
  aggregator: string; sites: Site[]; live: RunSummary | null; rounds: RoundPoint[]
}) {
  const reduced = useReducedMotion()
  const last = rounds.at(-1)
  const W = 720, H = 240, SX = 470
  const agg = { x: 110, y: H / 2, w: 150, h: 52 }
  const ys = sites.map((_, i) => (sites.length === 1 ? H / 2 : 36 + (i * (H - 72)) / (sites.length - 1)))
  const perSite = last && last.replied ? Math.round(last.bytesUp / last.replied) : 0

  return (
    <div className="grid gap-10 pb-10 lg:grid-cols-[minmax(0,1fr)_240px] lg:items-center">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img"
        aria-label={`${sites.filter((s) => s.status === "online").length} of ${sites.length} sites online; ${live ? `run ${live.run}, round ${live.rounds}` : "no run in progress"}`}>
        {sites.map((s, i) => {
          const y = ys[i], online = s.status === "online"
          const x0 = agg.x + agg.w / 2
          const d = `M ${SX - 10} ${y} C ${SX - 150} ${y}, ${x0 + 130} ${agg.y}, ${x0} ${agg.y}`
          return (
            <g key={s.name}>
              <path id={`link-${i}`} d={d} fill="none" stroke={online ? "var(--chart-3)" : "var(--border)"} strokeWidth={1}
                strokeDasharray={online ? undefined : "3 4"} />
              {online && live && !reduced && (
                <circle r="3" className="fill-primary">
                  <animateMotion dur="2.6s" begin={`${i * 0.4}s`} repeatCount="indefinite" calcMode="linear">
                    <mpath href={`#link-${i}`} />
                  </animateMotion>
                </circle>
              )}
              <g transform={`translate(${SX}, ${y})`}>
                <circle r="5" fill={online ? "var(--primary)" : "var(--background)"} stroke={online ? "none" : "var(--muted-foreground)"} />
                <text x="16" y="-2" className="fill-foreground text-[13.5px] font-medium">{s.name}</text>
                <text x="16" y="15" className="fill-muted-foreground text-[12px]">{online ? s.machine : `${s.machine}, offline`}</text>
              </g>
            </g>
          )
        })}
        <rect x={agg.x - agg.w / 2} y={agg.y - agg.h / 2} width={agg.w} height={agg.h} rx="8" fill="var(--background)" stroke="var(--foreground)" strokeWidth="1.25" />
        <text x={agg.x} y={agg.y - 3} textAnchor="middle" className="fill-foreground text-[13px] font-medium">Aggregator</text>
        <text x={agg.x} y={agg.y + 14} textAnchor="middle" className="fill-muted-foreground text-[11.5px]">{aggregator}</text>
      </svg>
      {live && last ? (
        <dl className="grid grid-cols-2 gap-x-6 gap-y-5 lg:grid-cols-1">
          <div className="col-span-2 grid gap-0.5 lg:col-span-1">
            <dt className="text-[13px] text-muted-foreground">Run {live.run}</dt>
            <dd className="text-[20px] font-medium tracking-tight">Round {last.round} of {live.targetRounds ?? "?"}</dd>
          </div>
          <div className="grid gap-0.5"><dt className="text-[13px] text-muted-foreground">Accuracy</dt><dd className="num text-[15px]">{last.accuracy?.toFixed(4) ?? "—"}</dd></div>
          <div className="grid gap-0.5"><dt className="text-[13px] text-muted-foreground">Sites replied</dt><dd className="num text-[15px]">{last.replied} of {last.asked}</dd></div>
          <div className="grid gap-0.5"><dt className="text-[13px] text-muted-foreground">Each site sent</dt><dd className="num text-[15px]">{fmtBytes(perSite)}</dd></div>
          <div className="grid gap-0.5"><dt className="text-[13px] text-muted-foreground">Raw data sent</dt><dd className="text-[15px]">None</dd></div>
        </dl>
      ) : (
        <p className="text-[14px] text-muted-foreground">No run in progress. Start one from New run.</p>
      )}
    </div>
  )
}
