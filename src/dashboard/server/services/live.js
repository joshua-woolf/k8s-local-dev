import { KubeConfig, Watch } from '@kubernetes/client-node'
import { readFile } from 'node:fs/promises'
import { get } from 'node:https'
import { pipeline } from 'node:stream'
import { KubernetesService } from './kubernetes.js'

const paths = [
  '/api/v1/services', '/apis/networking.k8s.io/v1/ingresses',
  '/apis/discovery.k8s.io/v1/endpointslices', '/apis/cert-manager.io/v1/certificates',
  '/api/v1/namespaces/applications/pods',
]

// Share a single set of Kubernetes watches across tabs. Send invalidations only.
export class Changes {
  constructor(watcher) {
    this.watcher = watcher
    this.clients = new Set()
    this.controllers = new Set()
  }

  notify() {
    if (this.timer) return
    this.timer = setTimeout(() => {
      this.timer = null
      for (const client of this.clients) client.write('data: refresh\n\n')
    }, 350)
  }

  async watch(path) {
    if (this.closed) return
    let controller
    let ended = false
    const done = () => {
      if (ended) return
      ended = true
      this.controllers.delete(controller)
      if (!this.closed) setTimeout(() => this.watch(path), 3000).unref()
    }
    try {
      controller = await this.watcher.watch(path, { timeoutSeconds: 300 }, () => this.notify(), done)
      if (this.closed || ended) controller.abort()
      else this.controllers.add(controller)
      this.notify()
    }
    catch { done() }
  }

  subscribe(res) {
    res.set({ 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no' })
    res.write('data: refresh\n\n')
    this.clients.add(res)
    res.once('close', () => this.clients.delete(res))
    if (!this.heartbeat) {
      this.heartbeat = setInterval(() => {
        for (const client of this.clients) client.write(': ping\n\n')
      }, 15000)
      for (const path of paths) this.watch(path)
    }
  }

  close() {
    this.closed = true
    clearInterval(this.heartbeat)
    clearTimeout(this.timer)
    for (const controller of this.controllers) controller.abort()
    for (const client of this.clients) client.end()
  }
}

let changes
export function events(_req, res) {
  if (!changes) {
    const config = new KubeConfig()
    config.loadFromCluster()
    changes = new Changes(new Watch(config))
  }
  changes.subscribe(res)
}

const streams = new Set()
export function closeStreams() {
  changes?.close()
  for (const res of streams) res.end()
}

export async function logs(req, res) {
  const pod = req.params.pod
  const items = await new KubernetesService().getDashboardItems()
  if (!items.some(item => item.logs?.includes(pod))) return res.sendStatus(404)
  const account = '/var/run/secrets/kubernetes.io/serviceaccount/'
  const [token, ca] = await Promise.all([readFile(account + 'token', 'utf8'), readFile(account + 'ca.crt')])
  if (res.destroyed) return
  res.set({ 'Content-Type': 'text/plain', 'Cache-Control': 'no-store' })
  streams.add(res)
  const endpoint = new URL(`https://kubernetes.default.svc/api/v1/namespaces/applications/pods/${encodeURIComponent(pod)}/log`)
  endpoint.search = 'container=app&follow=true&tailLines=80&timestamps=true'
  const request = get(endpoint, { ca, headers: { Authorization: 'Bearer ' + token } }, upstream => {
    if (upstream.statusCode !== 200) {
      upstream.resume()
      return res.sendStatus(502)
    }
    pipeline(upstream, res, () => streams.delete(res))
  })
  request.on('error', () => {
    if (!res.headersSent && !res.destroyed) res.sendStatus(502)
    else res.end()
  })
  res.once('close', () => {
    streams.delete(res)
    request.destroy()
  })
}

const queries = {
  cpu: '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))',
  memory: '100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))',
  storage: '100 * (1 - sum(node_filesystem_avail_bytes{mountpoint="/var"}) / sum(node_filesystem_size_bytes{mountpoint="/var"}))',
}
export async function overview(_req, res) {
  const metrics = {}
  if (process.env.OTEL_SDK_DISABLED !== 'true') {
    await Promise.all(Object.entries(queries).map(async ([name, query]) => {
      try {
        const response = await fetch('http://otel-lgtm.observability:9090/api/v1/query?query=' + encodeURIComponent(query),
          { signal: AbortSignal.timeout(2500) })
        const value = Number((await response.json()).data.result[0]?.value[1])
        if (Number.isFinite(value)) metrics[name] = Math.round(value)
      }
      catch { /* Discovery is still useful when telemetry is starting. */ }
    }))
  }
  res.json({ metrics, context: process.env.KUBE_CONTEXT })
}
