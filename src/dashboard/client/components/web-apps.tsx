import { ArrowUpRight } from 'lucide-react'
import type { Service } from '../../api'
import apps from '../apps.json'
import { CopyButton } from './copy-button'

function commandFor(context: string | undefined, action: string) {
  if (!context?.match(/^kind-[a-z0-9][a-z0-9-]*$/)) return
  const target = context === 'kind-local-dev' ? '' : ` CLUSTER_NAME=${context.slice(5)} KUBE_CONTEXT=${context}`
  return `make ${action}${target}`
}

export function webApps(services: Service[], query: string) {
  const urls = new Set(services.flatMap(service => service.urls))
  const ready = new Set(services.filter(service => service.status === 'ready').flatMap(service => service.urls))
  const installed = new Set(apps.filter(app => urls.has(`https://${app.host}.k8s.localhost`)).map(app => app.feature))
  const available = new Map<string, string>()
  const links = []
  for (const { name, host, path, purpose, feature } of apps) {
    const url = `https://${host}.k8s.localhost`
    const href = url + (path ?? '')
    if (![name, purpose, feature, href].some(value => value.toLowerCase().includes(query))) continue
    if (ready.has(url)) links.push({ name, href, purpose })
    // Core is a profile, not a service that can be enabled individually.
    else if (feature !== 'core' && !installed.has(feature) && !available.has(feature)) available.set(feature, name)
  }
  const nats = services.find(service => service.id === 'service:data/nats')
  const monitor = 'NATS monitor'.toLowerCase().includes(query)
  if (monitor && !nats) available.set('nats', 'NATS JetStream')
  return { links, available, monitor: monitor && nats?.status === 'ready', mailpit: ready.has('https://mail.k8s.localhost') }
}

type Props = { apps: ReturnType<typeof webApps>; context?: string }

export function WebApps({ apps: { links, available, monitor, mailpit }, context }: Props) {
  const forward = commandFor(context, 'forward SERVICE=nats-monitor')
  return (
    <section className="space-y-3" aria-label="Web apps">
      {(links.length > 0 || monitor) && <>
        <h2 className="font-semibold tracking-tight">Web apps</h2>
        <div className="flex flex-wrap gap-2">
          {links.map(({ name, href, purpose }) => (
            <a key={href} href={href} title={purpose} target="_blank" rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border bg-card px-3 py-2 text-sm font-medium shadow-xs hover:border-primary hover:text-primary">
              {name}<ArrowUpRight className="size-4 text-primary" />
            </a>
          ))}
        </div>
        {monitor && <p className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
          NATS monitor · Forward port 8222 before opening
          <a className="text-primary hover:underline" href="http://127.0.0.1:8222/" target="_blank" rel="noopener noreferrer">http://127.0.0.1:8222/</a>
          {forward && <CopyButton showLabel label="Copy forward command" value={forward} />}
        </p>}
      </>}
      {available.size > 0 && <div className="rounded-xl border border-dashed bg-muted/30 p-4">
        <h2 className="font-semibold tracking-tight">Available apps</h2>
        <p className="mt-1 text-sm text-muted-foreground">Copy an enable command and run it from the repository root. Ready apps will appear above.</p>
        <ul className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from(available, ([feature, name]) => {
            const command = commandFor(context, 'enable SERVICE=' + feature)
            const needsMail = feature === 'hoppscotch' && !mailpit
            const prerequisite = needsMail && commandFor(context, 'enable SERVICE=mailpit')
            return (
              <li key={feature} className="flex items-center justify-between rounded-lg border bg-card pl-3 text-sm">
                <span>{name}{needsMail && <small className="ml-2 text-muted-foreground">Requires Mailpit</small>}</span>
                {command && <CopyButton label={'Copy enable command for ' + name} value={prerequisite ? prerequisite + ' && ' + command : command} />}
              </li>
            )
          })}
        </ul>
      </div>}
    </section>
  )
}
