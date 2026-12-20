import { useEffect, useState } from 'react'
import { EyeOff, KeyRound } from 'lucide-react'
import type { Credentials } from '../../api'
import { Button } from './ui/button'
import { CopyButton } from './copy-button'

function connectionString({ profile, fields }: Credentials) {
  const targets: Record<string, string> = {
    postgres: 'postgresql://postgres.k8s.localhost:5432/app',
    valkey: 'redis://valkey.k8s.localhost:6379/0',
    clickhouse: 'https://clickhouse.k8s.localhost/?database=app',
  }
  if (!Object.hasOwn(targets, profile)) return
  const url = new URL(targets[profile])
  const values = Object.fromEntries(fields.map(f => [f.label, f.value]))
  url.username = values.Username
  url.password = values.Password
  return url.href
}

export function CredentialPanel({ profile }: { profile: string }) {
  const [open, setOpen] = useState(false)
  const [credentials, setCredentials] = useState<Credentials>()
  const [error, setError] = useState(false)

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    let timer: number
    const hide = () => {
      controller.abort()
      setCredentials(undefined)
      setOpen(false)
    }
    const visibility = () => { if (document.hidden) hide() }
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', hide)

    async function reveal() {
      const response = await fetch(`/api/credentials/${encodeURIComponent(profile)}`, {
        cache: 'no-store', signal: controller.signal,
      })
      if (!response.ok) throw new Error('Credentials unavailable')
      const result: Credentials = await response.json()
      if (controller.signal.aborted || document.hidden) return
      setCredentials(result)
      timer = window.setTimeout(hide, 30_000)
    }
    reveal().catch(() => {
      if (!controller.signal.aborted) {
        setError(true)
        setOpen(false)
      }
    })
    return () => {
      controller.abort()
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pagehide', hide)
    }
  }, [open, profile])

  const uri = credentials && connectionString(credentials)
  return (
    <section className="credential-content flex flex-col items-start gap-1 lg:items-end">
      {error && <span className="text-xs text-destructive" role="alert">Credentials unavailable</span>}
      {!credentials ? (
        <Button variant="outline" size="sm" className="bg-card text-xs" disabled={open}
          onClick={() => { setError(false); setOpen(true) }}>
          <KeyRound />{open ? 'Loading…' : error ? 'Try again' : 'Reveal credentials'}
        </Button>
      ) : (
        <>
          <Button variant="outline" size="sm" onClick={() => { setOpen(false); setCredentials(undefined) }}>
            <EyeOff />Hide credentials
          </Button>
          <div className="w-full min-w-0 rounded-md bg-muted px-2 py-1 text-xs">
            {credentials.fields.map(field => (
              <div key={field.label} data-sensitive={field.sensitive || undefined} className="flex items-center gap-2">
                <span className="text-muted-foreground">{field.label}</span>
                <code className="ml-auto [overflow-wrap:anywhere]">{field.value}</code>
                <CopyButton value={field.value} label={`Copy ${field.label}`} />
              </div>
            ))}
          </div>
          {uri && <CopyButton value={uri} label="Copy connection string" showLabel />}
        </>
      )}
    </section>
  )
}
