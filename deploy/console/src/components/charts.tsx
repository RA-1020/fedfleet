import * as React from "react"
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, XAxis, YAxis } from "recharts"

import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from "@/components/ui/chart"
import type { RoundPoint } from "@/lib/api"

export const fmt = {
  acc: (v: number) => v.toFixed(4),
  bytes: (v: number) => (v >= 1e6 ? `${(v / 1e6).toFixed(2)} MB` : `${(v / 1e3).toFixed(1)} kB`),
  s: (v: number) => `${v.toFixed(1)} s`,
  usd: (v: number) => `$${v.toFixed(5)}`,
}

// Shared chart styling: horizontal hairlines only, quiet 12 px axis text, no axis lines.
const tick = { fontSize: 12, fill: "var(--muted-foreground)" }
const grid = <CartesianGrid vertical={false} stroke="var(--border)" />

export interface SeriesSpec { key: string; label: string; color: string }

function Legend({ series, bars }: { series: SeriesSpec[]; bars?: boolean }) {
  if (series.length < 2) return null
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[12.5px] text-muted-foreground">
      {series.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className={bars ? "size-2.5 rounded-[3px]" : "h-0.5 w-3 rounded-full"} style={{ background: s.color }} aria-hidden="true" />{s.label}
        </li>
      ))}
    </ul>
  )
}

export function ChartPanel({ title, description, aside, children }: {
  title: string; description?: string; aside?: React.ReactNode; children: React.ReactNode
}) {
  return (
    <figure className="grid gap-4">
      <figcaption className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="grid gap-0.5">
          <span className="text-[14px] font-medium">{title}</span>
          {description && <span className="text-[12.5px] text-muted-foreground">{description}</span>}
        </div>
        {aside}
      </figcaption>
      {children}
    </figure>
  )
}

// A dot and value on the last point only, so the current number reads without a tooltip.
function lastDot(len: number, color: string, format: (v: number) => string) {
  return (p: { cx?: number; cy?: number; index?: number; value?: number | number[] }) => {
    const v = Array.isArray(p.value) ? p.value[1] : p.value   // areas pass [base, value]
    if (p.index !== len - 1 || p.cx == null || p.cy == null || v == null) return <g key={`d${p.index}`} />
    return (
      <g key="last">
        <circle cx={p.cx} cy={p.cy} r={3.5} fill={color} />
        <text x={p.cx - 8} y={p.cy - 10} textAnchor="end" fontSize={12} fontWeight={500} fill="var(--foreground)" className="num">{format(v)}</text>
      </g>
    )
  }
}

function Tip({ config, format }: { config: ChartConfig; format?: (v: number) => string }) {
  return (
    <ChartTooltipContent indicator="line"
      formatter={(v, name) => (
        <div className="flex w-full items-center justify-between gap-4">
          <span className="text-muted-foreground">{config[String(name)]?.label ?? String(name)}</span>
          <span className="num font-medium">{format ? format(Number(v)) : String(v)}</span>
        </div>
      )} />
  )
}

// Accuracy by round, or the data the sites sent each round.
export function RoundsChart({ rounds, title, description }: { rounds: RoundPoint[]; title: string; description: string }) {
  const [view, setView] = React.useState<"accuracy" | "bytes">("accuracy")
  const data = rounds.map((r) => ({ label: `${r.round}`, accuracy: r.accuracy, bytes: r.bytesUp }))
  const config = {
    accuracy: { label: "Accuracy", color: "var(--chart-1)" },
    bytes: { label: "Sent by sites", color: "var(--chart-2)" },
  } satisfies ChartConfig
  const accs = rounds.map((r) => r.accuracy ?? 0)
  // Even ticks, at most six: the smallest of 0.01, 0.02, 0.05, 0.1 that fits the range.
  const span = Math.max(...accs) - Math.min(...accs) + 0.01
  const step = [0.01, 0.02, 0.05, 0.1].find((x) => span / x <= 5) ?? 0.2
  const lo = Math.max(0, +(Math.floor((Math.min(...accs) - 0.005) / step) * step).toFixed(2))
  const hi = Math.min(1, +(Math.ceil((Math.max(...accs) + 0.005) / step) * step).toFixed(2))
  const ticks = Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => +(lo + i * step).toFixed(2))
  const moved = rounds.find((r) => r.note?.startsWith("Resumed"))
  const toggle = (
    <div className="flex gap-1 text-[13px]" role="tablist" aria-label="Chart">
      {([["accuracy", "Accuracy"], ["bytes", "Data sent"]] as const).map(([k, l]) => (
        <button key={k} type="button" role="tab" aria-selected={view === k} onClick={() => setView(k)}
          className={`rounded-md px-2 py-1 transition-colors ${view === k ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
          {l}
        </button>
      ))}
    </div>
  )
  return (
    <ChartPanel title={title} description={description} aside={toggle}>
      <ChartContainer config={config} className="aspect-auto h-[240px] w-full">
        {view === "accuracy" ? (
          <LineChart data={data} margin={{ left: 0, right: 16, top: 20, bottom: 0 }}>
            {grid}
            <XAxis dataKey="label" tickLine={false} axisLine={false} tickMargin={10} tick={tick} />
            <YAxis domain={[lo, hi]} ticks={ticks} tickLine={false} axisLine={false} width={40} tick={tick} tickFormatter={(v: number) => v.toFixed(2)} />
            {moved && (
              <ReferenceLine x={`${moved.round}`} stroke="var(--chart-3)" strokeDasharray="3 3"
                label={{ value: "Resumed on a rebuilt aggregator", position: "insideTopLeft", fontSize: 12, fill: "var(--muted-foreground)", offset: 6 }} />
            )}
            <ChartTooltip cursor={{ stroke: "var(--border)" }} content={<Tip config={config} format={fmt.acc} />} />
            <Line dataKey="accuracy" type="linear" stroke="var(--color-accuracy)" strokeWidth={2}
              dot={lastDot(data.length, "var(--chart-1)", fmt.acc)} activeDot={{ r: 3.5, strokeWidth: 0 }} isAnimationActive={false} />
          </LineChart>
        ) : (
          <BarChart data={data} margin={{ left: 0, right: 16, top: 20, bottom: 0 }}>
            {grid}
            <XAxis dataKey="label" tickLine={false} axisLine={false} tickMargin={10} tick={tick} />
            <YAxis tickLine={false} axisLine={false} width={56} tick={tick} tickFormatter={(v: number) => fmt.bytes(v)} />
            <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<Tip config={config} format={fmt.bytes} />} />
            <Bar dataKey="bytes" fill="var(--chart-2)" radius={[4, 4, 0, 0]} maxBarSize={18} isAnimationActive={false} />
          </BarChart>
        )}
      </ChartContainer>
    </ChartPanel>
  )
}

type Kind = "area" | "line" | "bar" | "stacked"

// One history panel for the Metrics page. Panels that share a syncId move one crosshair together,
// so hovering round 4 in one chart shows round 4 in every chart of the group.
export function MetricCard({ title, description, kind, data, series, yFormat, valueFormat, footer, reference, yDomain, yWidth = 48, integer, yTicks, syncId }: {
  title: string; description: string; kind: Kind; data: Record<string, unknown>[]; series: SeriesSpec[]
  yFormat?: (v: number) => string; valueFormat?: (v: number) => string; footer?: React.ReactNode; reference?: { y: number; label: string } | null
  yDomain?: [number | string, number | string]; yWidth?: number; integer?: boolean; yTicks?: number[]; syncId?: string
}) {
  const config = Object.fromEntries(series.map((s) => [s.key, { label: s.label, color: s.color }])) satisfies ChartConfig
  const f = yFormat ?? ((v: number) => String(v))
  const vf = valueFormat ?? f   // tooltips and the last-point label can carry more precision than the axis
  const margin = { left: 0, right: 12, top: 18, bottom: 0 }
  const axes = (
    <>
      {grid}
      <XAxis dataKey="label" tickLine={false} axisLine={false} tickMargin={10} minTickGap={16} tick={tick} />
      <YAxis tickLine={false} axisLine={false} width={yWidth} domain={yDomain ?? [0, "auto"]} allowDecimals={!integer} ticks={yTicks}
        tickCount={4} tick={tick} tickFormatter={(v: number) => f(v)} />
      {reference && <ReferenceLine y={reference.y} stroke="var(--chart-4)" strokeDasharray="3 3"
        label={{ value: reference.label, position: "insideTopRight", fontSize: 12, fill: "var(--muted-foreground)" }} />}
    </>
  )
  const single = series.length === 1
  const bars = kind === "bar" || kind === "stacked"
  const cursor = { stroke: "var(--muted-foreground)", strokeOpacity: 0.35 }
  let chart: React.ReactElement
  if (!bars && single && !yDomain) {
    // One series measured from zero: a faint flat fill under the line shows the quantity, not just its shape.
    const s = series[0]
    chart = (
      <AreaChart data={data} margin={margin} syncId={syncId}>
        {axes}
        <ChartTooltip cursor={cursor} content={<Tip config={config} format={vf} />} />
        <Area dataKey={s.key} type="linear" stroke={s.color} strokeWidth={2} fill={s.color} fillOpacity={0.08} connectNulls={false}
          isAnimationActive={false} dot={lastDot(data.length, s.color, vf)} activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--background)" }} />
      </AreaChart>
    )
  } else if (!bars) {
    chart = (
      <LineChart data={data} margin={margin} syncId={syncId}>
        {axes}
        <ChartTooltip cursor={cursor} content={<Tip config={config} format={vf} />} />
        {series.map((s) => (
          <Line key={s.key} dataKey={s.key} type="linear" stroke={s.color} strokeWidth={2} connectNulls={false} isAnimationActive={false}
            dot={single ? lastDot(data.length, s.color, vf) : false} activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--background)" }} />
        ))}
      </LineChart>
    )
  } else {
    chart = (
      <BarChart data={data} margin={margin} syncId={syncId}>
        {axes}
        <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<Tip config={config} format={vf} />} />
        {series.map((s, i) => (
          // A 2px surface stroke keeps stacked segments visibly separate.
          <Bar key={s.key} dataKey={s.key} fill={s.color} stackId={kind === "stacked" ? "a" : undefined} maxBarSize={16} isAnimationActive={false}
            stroke={kind === "stacked" ? "var(--background)" : undefined} strokeWidth={kind === "stacked" ? 2 : 0}
            radius={kind === "stacked" ? (i === series.length - 1 ? [4, 4, 0, 0] : [0, 0, 0, 0]) : [4, 4, 0, 0]} />
        ))}
      </BarChart>
    )
  }
  return (
    <ChartPanel title={title} description={description} aside={<Legend series={series} bars={bars} />}>
      <ChartContainer config={config} className="aspect-auto h-[180px] w-full">{chart}</ChartContainer>
      {footer && <p className="text-[12.5px] text-muted-foreground">{footer}</p>}
    </ChartPanel>
  )
}

// Share of a daily budget as one thin bar: the number carries it, the bar shows the proportion.
export function BudgetGauge({ used, budget, unit }: { used: number; budget: number; unit: string }) {
  const share = Math.min(1, used / budget)
  const color = share > 0.85 ? "bg-destructive" : share > 0.6 ? "bg-warning" : "bg-primary"
  return (
    <div className="grid gap-2.5">
      <div className="flex items-baseline gap-1.5">
        <span className="num text-[22px] font-medium tracking-tight">{used}</span>
        <span className="text-[13px] text-muted-foreground">of {budget} {unit}</span>
      </div>
      <div className="h-1 w-full overflow-hidden rounded-full bg-secondary" role="meter" aria-valuemin={0} aria-valuemax={budget} aria-valuenow={used}
        aria-label={`${used} of ${budget} ${unit}`}>
        <div className={`h-full rounded-full ${color}`} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  )
}
