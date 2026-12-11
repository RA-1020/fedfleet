import { Menu } from "lucide-react"
import * as React from "react"
import { NavLink, useLocation } from "react-router-dom"

import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet"
import { DEMO, type Me } from "@/lib/api"

// Two groups, told apart by space rather than labels: the work people do, then watching the system.
const groups = [
  [["/", "Overview"], ["/runs", "Runs"], ["/new", "New run"], ["/models", "Models"], ["/sites", "Sites"]],
  [["/metrics", "Metrics"], ["/operations", "Operations"]],
]

function Mark() {
  // The federation in miniature: an aggregator joined to three sites.
  return (
    <svg viewBox="0 0 20 20" className="size-5" aria-hidden="true">
      <path d="M10 10 3.5 4.5M10 10l6.5-5.5M10 10v6.5" stroke="currentColor" strokeWidth="1.25" className="text-muted-foreground" />
      <rect x="7" y="7" width="6" height="6" rx="1.5" className="fill-foreground" />
      <circle cx="3.5" cy="4.5" r="2" className="fill-primary" />
      <circle cx="16.5" cy="4.5" r="2" className="fill-primary" />
      <circle cx="10" cy="16.5" r="2" className="fill-primary" />
    </svg>
  )
}

function Nav({ me, onNavigate }: { me: Me | null; onNavigate?: () => void }) {
  const { pathname } = useLocation()
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-8">
        <Mark />
        <span className="text-[15px] font-semibold tracking-tight">FedFleet</span>
      </div>
      <nav className="flex flex-col gap-6" aria-label="Main">
        {groups.map((g, i) => (
          <ul key={i} className="flex flex-col gap-0.5">
            {g.map(([to, label]) => {
              const active = to === "/" ? pathname === "/" : pathname.startsWith(to)
              return (
                <li key={to}>
                  <NavLink to={to} onClick={onNavigate}
                    className={`block rounded-md px-2 py-1.5 text-[14px] transition-colors ${active ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
                    {label}
                  </NavLink>
                </li>
              )
            })}
          </ul>
        ))}
      </nav>
      <div className="mt-auto grid gap-0.5 px-2 text-[13px]">
        <span className="font-medium">{me?.user ?? "Signing in"}</span>
        <span className="text-muted-foreground">{me ? (me.role === "operator" ? "Operator" : "Member") : " "}</span>
        {DEMO && <span className="pt-3 text-muted-foreground">Showing sample data</span>}
      </div>
    </div>
  )
}

export function AppShell({ me, children }: { me: Me | null; children: React.ReactNode }) {
  const [open, setOpen] = React.useState(false)
  return (
    <div className="flex min-h-svh">
      <aside className="sticky top-0 hidden h-svh w-52 shrink-0 border-r px-3 py-5 md:block">
        <Nav me={me} />
      </aside>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 border-b px-4 py-2.5 md:hidden">
          <Sheet open={open} onOpenChange={setOpen}>
            <SheetTrigger asChild><Button variant="ghost" size="icon" aria-label="Open navigation"><Menu /></Button></SheetTrigger>
            <SheetContent side="left" className="w-60 px-3 py-5">
              <SheetTitle className="sr-only">Navigation</SheetTitle>
              <Nav me={me} onNavigate={() => setOpen(false)} />
            </SheetContent>
          </Sheet>
          <span className="text-[15px] font-semibold tracking-tight">FedFleet</span>
        </div>
        <main className="mx-auto w-full max-w-[1160px] px-5 pt-8 pb-16 md:px-10 md:pt-10">{children}</main>
      </div>
    </div>
  )
}
