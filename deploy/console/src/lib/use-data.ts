import * as React from "react"
import { toast } from "sonner"

// Answers already loaded, by key: a page shows what it had the moment it opens again, and
// refreshes behind it. Only for pages that pass a key.
const remembered = new Map<string, unknown>()

// Load once, then refresh every `everyMs` (the console polls /overview; the API keeps Flower's
// answers fresh in the background, so polling stays cheap for the aggregator). `deps` reloads
// when they change; `reload` refreshes at once, after a change. With `key`, the last answer is
// shown immediately when the page opens again.
export function useData<T>(load: () => Promise<T>, everyMs?: number, deps: React.DependencyList = [], key?: string) {
  const [data, setData] = React.useState<T | null>(() => (key ? (remembered.get(key) as T | undefined) ?? null : null))
  const [error, setError] = React.useState<string | null>(null)
  const [tick, setTick] = React.useState(0)
  React.useEffect(() => {
    let live = true
    if (key) setData((remembered.get(key) as T | undefined) ?? null)
    const run = () => load().then((d) => {
      if (!live) return
      if (key) remembered.set(key, d)
      setData(d); setError(null)
    }).catch((e) => live && setError(e instanceof Error ? e.message : String(e)))
    run()
    const t = everyMs ? setInterval(run, everyMs) : undefined
    return () => { live = false; if (t) clearInterval(t) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, key, ...deps])
  const reload = React.useCallback(() => setTick((n) => n + 1), [])
  return { data, error, reload }
}

// One change (start, stop, approve...): busy while it runs, then a toast with the API's answer
// or its reason for refusing.
export function useAction() {
  const [busy, setBusy] = React.useState(false)
  const run = React.useCallback(async <T,>(fn: () => Promise<T>, done?: (v: T) => void, describe?: (v: T) => string) => {
    setBusy(true)
    try {
      const v = await fn()
      const msg = describe ? describe(v) : typeof v === "string" ? v : (v as { message?: string })?.message
      if (msg) toast(msg)
      done?.(v)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }, [])
  return { busy, run }
}
