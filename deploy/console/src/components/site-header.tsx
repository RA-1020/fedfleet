import * as React from "react"

// The page's title, one line on what it is for, and its actions on the right.
export function PageHeader({ title, description, children }: { title: string; description?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 pb-8">
      <div className="grid max-w-[68ch] gap-1.5">
        <h1 className="text-[22px] font-semibold leading-tight tracking-tight">{title}</h1>
        {description && <p className="text-[14px] leading-relaxed text-muted-foreground">{description}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </header>
  )
}

// A section: a hairline, a small heading, then content. Space does the rest; no boxes.
export function Section({ title, description, actions, children, className = "" }: {
  title?: string; description?: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; className?: string
}) {
  return (
    <section className={`border-t pt-6 pb-10 ${className}`}>
      {(title || actions) && (
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2 pb-5">
          <div className="grid gap-1">
            {title && <h2 className="text-[15px] font-medium">{title}</h2>}
            {description && <p className="max-w-[68ch] text-[13px] text-muted-foreground">{description}</p>}
          </div>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  )
}

// Key numbers in a row: label, value, optional note. No boxes around them.
export function Stats({ items }: { items: { label: string; value: React.ReactNode; note?: string }[] }) {
  return (
    <dl className="grid grid-cols-2 gap-x-10 gap-y-6 pb-10 sm:grid-cols-[repeat(auto-fit,minmax(140px,1fr))]">
      {items.map((x) => (
        <div key={x.label} className="grid content-start gap-1">
          <dt className="text-[13px] text-muted-foreground">{x.label}</dt>
          <dd className="num text-[22px] font-medium leading-tight tracking-tight">{x.value}</dd>
          {x.note && <dd className="text-[12.5px] text-muted-foreground">{x.note}</dd>}
        </div>
      ))}
    </dl>
  )
}
