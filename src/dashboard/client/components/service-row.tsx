import {
  Activity, ArrowUpRight, Blocks, ChartNoAxesColumn, Database, FileText, GitFork,
  LayoutDashboard, MonitorCog, Radio, ShieldCheck, SquareTerminal, TriangleAlert,
} from 'lucide-react'
import type { Service } from '../../api'
import { cn } from '@/lib/utils'
import { Badge } from './ui/badge'
import { Button } from './ui/button'
import { CopyButton } from './copy-button'
import { CredentialPanel } from './credentials'

const categories = {
  Applications: [Blocks, 'bg-blue-500/10 text-primary'],
  Data: [Database, 'bg-violet-500/10 text-violet-600 dark:text-violet-300'],
  'Data tools': [MonitorCog, 'bg-cyan-500/10 text-cyan-700 dark:text-cyan-300'],
  Observability: [Activity, 'bg-orange-500/10 text-orange-600 dark:text-orange-300'],
} as const

function ServiceInfo({ service }: { service: Service }) {
  const [CategoryIcon, colour] = Object.hasOwn(categories, service.category)
    ? categories[service.category as keyof typeof categories]
    : categories.Applications
  const Icon = service.name === 'Dashboard' ? LayoutDashboard : service.name === 'Kafka' ? Radio : CategoryIcon
  const status = {
    ready: 'bg-emerald-500/10 text-success',
    unavailable: 'bg-red-500/10 text-destructive',
    unknown: 'bg-muted text-muted-foreground',
  }
  return (
    <div className="flex items-start gap-3">
      <div className={cn('grid size-10 shrink-0 place-items-center rounded-lg', colour)}><Icon size={20} /></div>
      <div className="min-w-0 [overflow-wrap:anywhere]">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="service-name font-semibold tracking-tight">{service.name}</h3>
          <Badge className={cn(`status-${service.status}`, 'capitalize', status[service.status])}>
            <span className="size-1.5 rounded-full bg-current" />{service.status}
          </Badge>
        </div>
        <p className="mt-0.5 font-mono text-xs text-muted-foreground">{service.namespace} / {service.resourceName}</p>
        {service.description && <p className="mt-1 text-[13px] text-muted-foreground">{service.description}</p>}
        {service.reason && <p className="mt-1 text-sm text-destructive">{service.reason}</p>}
      </div>
    </div>
  )
}

function Certificate({ cert }: { cert: NonNullable<Service['certificate']> }) {
  const expires = cert.expires && new Date(cert.expires)
  const healthy = cert.ready && expires && expires.getTime() - Date.now() > 7 * 86400000
  const Icon = healthy ? ShieldCheck : TriangleAlert
  return (
    <p className={cn('flex items-center gap-1.5 text-xs', healthy ? 'text-muted-foreground' : 'text-destructive')}>
      <Icon size={14} className={healthy ? 'text-success' : ''} />
      {cert.ready && expires ? 'TLS expires ' + expires.toLocaleDateString() : 'TLS · ' + (cert.reason || 'Pending')}
    </p>
  )
}

function Explore({ service }: { service: Service }) {
  const { namespace, resourceName } = service
  const selector = `namespace="${namespace}",pod=~"${resourceName}.*"`
  const links = [
    ['Metrics', ChartNoAxesColumn, 'prometheus', `sum(rate(container_cpu_usage_seconds_total{${selector}}[5m])) by (pod)`],
    ['Logs', FileText, 'loki', `{${selector}}`],
    ['Traces', GitFork, 'tempo', `{ resource.service.name = "${resourceName}" }`],
  ] as const
  return links.map(([label, Icon, datasource, expr]) => {
    const pane = {
      datasource,
      queries: [{ refId: 'A', expr, query: expr, queryType: datasource === 'tempo' ? 'traceql' : undefined }],
      range: { from: 'now-1h', to: 'now' },
    }
    const href = 'https://grafana.k8s.localhost/explore?schemaVersion=1&panes=' + encodeURIComponent(JSON.stringify({ local: pane }))
    return (
      <a key={label} href={href} target="_blank" rel="noopener noreferrer"
        className="flex items-center gap-1 py-1 text-xs font-medium text-muted-foreground hover:text-primary">
        <Icon size={14} />{label}
      </a>
    )
  })
}

type Props = { service: Service; grafana: boolean; onLogs: (pod: string) => void }

export function ServiceRow({ service, grafana, onLogs }: Props) {
  return (
    <article className="service-card grid gap-3 p-4 sm:p-5 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_minmax(0,0.85fr)] lg:items-center lg:gap-6">
      <ServiceInfo service={service} />
      <div className="min-w-0 space-y-1 text-[13px] [overflow-wrap:anywhere]">
        {service.urls.map(url => (
          <div key={url} className="flex items-center gap-1">
            <a href={url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1 font-medium text-primary hover:underline">
              {url}<ArrowUpRight className="size-4 shrink-0" />
            </a>
            <CopyButton label="Copy URL" value={url} />
          </div>
        ))}
        {service.certificate && <Certificate cert={service.certificate} />}
        {service.connections.map(({ label, endpoint, command }) => (
          <div key={endpoint}>
            <div className="flex items-center gap-1"><code>{endpoint}</code><CopyButton label="Copy endpoint" value={endpoint} /></div>
            <span className="text-xs text-muted-foreground">{label}</span>
            {command && (
              <div className="mt-2 flex items-start gap-1 rounded-md bg-muted p-2">
                <code className="text-xs">{command}</code>
                <CopyButton label="Copy port-forward command" value={command} />
              </div>
            )}
          </div>
        ))}
        {service.logs?.map(pod => (
          <Button key={pod} title={pod} size="sm" variant="secondary" className="mr-1" onClick={() => onLogs(pod)}>
            <SquareTerminal />Live logs
          </Button>
        ))}
      </div>
      <div className="min-w-0 space-y-2">
        {service.hasCredentials && service.credentialProfile && (
          <CredentialPanel key={service.credentialProfile} profile={service.credentialProfile} />
        )}
        {grafana && <div className="flex flex-wrap gap-x-4 lg:justify-end"><Explore service={service} /></div>}
      </div>
    </article>
  )
}
