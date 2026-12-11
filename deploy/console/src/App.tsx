import { HashRouter, Route, Routes } from "react-router-dom"

import { AppShell } from "@/components/app-sidebar"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { api, MeContext } from "@/lib/api"
import { useData } from "@/lib/use-data"
import { MetricsPage } from "@/pages/metrics"
import { ModelsPage } from "@/pages/models"
import { NewRunPage } from "@/pages/new-run"
import { OperationsPage } from "@/pages/operations"
import { OverviewPage } from "@/pages/overview"
import { RunPage, RunsPage } from "@/pages/runs"
import { SitesPage } from "@/pages/sites"

// Hash routes (/#/runs/mig): the console is static files, served by the gateway or as a preview,
// with no server-side routing.
export default function App() {
  const { data: me } = useData(api.me)
  return (
    <HashRouter>
      <MeContext.Provider value={me}>
      <TooltipProvider>
        <AppShell me={me}>
            <Routes>
              <Route path="/" element={<OverviewPage />} />
              <Route path="/runs" element={<RunsPage />} />
              <Route path="/runs/:name" element={<RunPage />} />
              <Route path="/new" element={<NewRunPage />} />
              <Route path="/models" element={<ModelsPage />} />
              <Route path="/sites" element={<SitesPage />} />
              <Route path="/metrics" element={<MetricsPage />} />
              <Route path="/operations" element={<OperationsPage />} />
            </Routes>
        </AppShell>
        <Toaster position="bottom-right" />
      </TooltipProvider>
      </MeContext.Provider>
    </HashRouter>
  )
}
