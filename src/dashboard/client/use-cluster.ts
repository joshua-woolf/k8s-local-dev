import { useCallback, useEffect, useRef, useState } from 'react'
import type { Overview, Service } from '../api'

export function useCluster() {
  const [services, setServices] = useState<Service[]>([])
  const [overview, setOverview] = useState<Overview>({ metrics: {} })
  const [error, setError] = useState('')
  const [updated, setUpdated] = useState<Date>()
  const [refreshing, setRefreshing] = useState(false)
  const [connected, setConnected] = useState(false)
  const pending = useRef<AbortController | null>(null)

  const refreshServices = useCallback(async () => {
    pending.current?.abort()
    const request = new AbortController()
    pending.current = request
    setRefreshing(true)
    try {
      const response = await fetch('/api/services', { signal: request.signal })
      if (!response.ok) throw new Error(`Dashboard API returned ${response.status}`)
      const items: Service[] = await response.json()
      if (request.signal.aborted) return
      setServices(items)
      setUpdated(new Date())
      setError('')
    } catch (error) {
      if (!request.signal.aborted) setError(error instanceof Error ? error.message : 'Request failed')
    } finally {
      if (!request.signal.aborted) setRefreshing(false)
    }
  }, [])

  const refreshOverview = useCallback(async () => {
    try {
      const response = await fetch('/api/overview', { signal: AbortSignal.timeout(5000) })
      if (response.ok) setOverview(await response.json())
    } catch { /* Metrics are optional and refreshed independently of discovery. */ }
  }, [])

  useEffect(() => {
    const events = new EventSource('/api/events')
    events.onopen = () => setConnected(true)
    events.onmessage = refreshServices
    events.onerror = () => setConnected(false)
    refreshServices()
    refreshOverview()
    const interval = setInterval(refreshOverview, 20_000)
    return () => {
      events.close()
      pending.current?.abort()
      clearInterval(interval)
    }
  }, [refreshOverview, refreshServices])

  return {
    services, overview, error, updated, refreshing, connected,
    refresh() {
      refreshServices()
      refreshOverview()
    },
  }
}
