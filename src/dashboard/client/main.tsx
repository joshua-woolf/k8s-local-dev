import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Boxes, Cpu, HardDrive, MemoryStick, Moon, RefreshCw, Search, ShipWheel, Sun,
} from 'lucide-react'
import type { Overview, Service } from '../api'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ServiceRow } from '@/components/service-row'
import { WebApps, webApps } from '@/components/web-apps'
import { Logs } from '@/components/logs'
import { cn } from '@/lib/utils'
import { useCluster } from './use-cluster'
import './styles.css'

const saved = localStorage.getItem('theme')
document.documentElement.classList.toggle('dark', saved ? saved === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches)

function Header({ context, connected }: { context?: string; connected: boolean }) {
  function toggleTheme() {
    const dark = document.documentElement.classList.toggle('dark')
    localStorage.setItem('theme', dark ? 'dark' : 'light')
  }
  return (
    <header className="border-b bg-card">
      <div className="mx-auto flex min-h-16 max-w-7xl items-center gap-3 px-4 sm:px-8">
        <ShipWheel className="size-8 text-primary" strokeWidth={2.2} />
        <div className="flex min-w-0 flex-col sm:flex-row sm:items-center sm:gap-4">
          <span className="font-semibold tracking-tight">Local Kubernetes</span>
          <span className="hidden text-border sm:block">/</span>
          <code className="truncate text-xs text-muted-foreground sm:text-sm">{context ?? 'kind-local-dev'}</code>
        </div>
        <span className="ml-auto flex items-center gap-2 text-xs font-medium text-muted-foreground">
          <span className={cn('size-2 rounded-full', connected ? 'bg-emerald-500' : 'bg-amber-500')} />
          {connected ? 'Live' : 'Reconnecting…'}
        </span>
        <Button variant="ghost" size="icon" onClick={toggleTheme} aria-label="Toggle colour theme">
          <Moon className="dark:hidden" /><Sun className="hidden dark:block" />
        </Button>
      </div>
    </header>
  )
}

const metrics = [
  ['cpu', 'Node CPU', Cpu, 'text-blue-500'],
  ['memory', 'Node memory', MemoryStick, 'text-violet-500'],
  ['storage', 'Storage · /var', HardDrive, 'text-amber-500'],
] as const

function Usage({ values, ready, total }: { values: Overview['metrics']; ready: number; total: number }) {
  if (!Object.keys(values).length) return null
  return (
    <Card className="grid grid-cols-2 gap-0 overflow-hidden py-0 shadow-xs md:grid-cols-4" role="region" aria-label="Cluster usage">
      <div className="flex flex-col gap-2 p-4 sm:px-6">
        <div className="flex items-center gap-2 text-sm text-muted-foreground"><Boxes size={16} />Services ready</div>
        <strong className="text-2xl font-semibold">{ready}<span className="text-base font-normal text-muted-foreground"> / {total}</span></strong>
        <progress className="text-emerald-500" aria-label="Services ready" max={total || 1} value={ready} />
      </div>
      {metrics.map(([key, label, Icon, colour]) => (
        <div key={key} className="flex flex-col gap-2 border-l p-4 max-md:nth-[n+3]:border-t max-md:nth-[3]:border-l-0 sm:px-6">
          <div className="flex items-center gap-2 text-sm text-muted-foreground"><Icon size={16} />{label}</div>
          <strong className="text-2xl font-semibold">{values[key] === undefined ? '—' : `${values[key]}%`}</strong>
          <progress className={colour} aria-label={label} max={100} value={values[key] ?? 0} />
        </div>
      ))}
    </Card>
  )
}

function matches(service: Service, query: string) {
  return [
    service.name, service.namespace, service.resourceName, service.category, service.description,
    ...service.urls, ...service.connections.flatMap(c => [c.label, c.endpoint, c.command]),
  ].some(value => value?.toLowerCase().includes(query))
}

const filters = ['All', 'Ready', 'Not ready'] as const

function App() {
  const { overview, services, refreshing, updated, connected, error, refresh } = useCluster()
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<typeof filters[number]>('All')
  const [pod, setPod] = useState<string>()
  const ready = services.filter(s => s.status === 'ready').length
  const grafana = services.some(s => s.urls.includes('https://grafana.k8s.localhost'))
  const search = query.trim().toLowerCase()
  const apps = updated && !error && filter === 'All' ? webApps(services, search) : undefined
  const showApps = apps && (apps.links.length > 0 || apps.available.size > 0 || apps.monitor)
  const filtered = services.filter(service =>
    (filter === 'All' || (filter === 'Ready') === (service.status === 'ready')) &&
    matches(service, search))
  const groups = Map.groupBy(filtered, service => service.category)

  return (
    <>
      <Header context={overview.context} connected={connected} />
      <main className="mx-auto flex max-w-7xl flex-col gap-6 px-4 py-7 sm:px-8 sm:py-9">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Cluster services</h1>
            <p className="mt-1 text-sm text-muted-foreground" aria-live="polite">
              {updated && <>{services.length} services · {ready} ready<span className="hidden sm:inline"> · Updated {updated.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span></>}
            </p>
          </div>
          <Button variant="outline" className="bg-card" onClick={refresh} disabled={refreshing}>
            <RefreshCw className={cn(refreshing && 'motion-safe:animate-spin')} />Refresh
          </Button>
        </div>
        <Usage values={overview.metrics} ready={ready} total={services.length} />
        <section aria-label="Dashboard controls" className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative w-full sm:max-w-md">
            <Search className="absolute top-3 left-3 size-4 text-muted-foreground" />
            <Input type="search" aria-label="Search services" placeholder="Search by name, namespace or URL"
              className="h-10 bg-card pl-9" value={query} onChange={event => setQuery(event.target.value)} />
          </div>
          <div className="flex gap-1 rounded-lg bg-accent p-1" role="group" aria-label="Filter by readiness">
            {filters.map(label => (
              <Button key={label} variant="ghost" size="sm" aria-pressed={filter === label}
                className="flex-1 text-muted-foreground aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-sm"
                onClick={() => setFilter(label)}>{label}</Button>
            ))}
          </div>
        </section>
        {error && <p role="alert" className="text-destructive">Could not read cluster services. {error}</p>}
        {!error && !updated && <p role="status">Reading the cluster…</p>}
        {showApps && <WebApps apps={apps} context={overview.context} />}
        {updated && !showApps && !filtered.length && (
          <div className="py-10 text-center text-muted-foreground" role="status">
            {services.length ? 'No matching services.' : 'No annotated services found.'}
            {services.length > 0 && <Button variant="link" onClick={() => { setQuery(''); setFilter('All') }}>Clear filters</Button>}
          </div>
        )}
        {Array.from(groups, ([category, items]) => (
          <section key={category}>
            <h2 className="mb-2.5 flex items-center gap-2 font-semibold tracking-tight">
              {category}<span className="rounded-md bg-accent px-1.5 text-xs leading-5 font-medium text-muted-foreground">{items.length}</span>
            </h2>
            <Card className="gap-0 divide-y py-0 shadow-xs">
              {items.map(service => <ServiceRow key={service.id} service={service} grafana={grafana} onLogs={setPod} />)}
            </Card>
          </section>
        ))}
        <footer className="pb-4 text-center text-xs text-muted-foreground">
          Service counts include only resources annotated with <code>localdev.dashboard/enabled: "true"</code>.
        </footer>
      </main>
      {pod && <Logs pod={pod} onClose={() => setPod(undefined)} />}
    </>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
