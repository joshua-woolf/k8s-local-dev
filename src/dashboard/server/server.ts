import express, { type RequestHandler } from 'express'
import { resolve } from 'node:path'
import { events, logs, overview, closeStreams } from './services/live.ts'
import { KubernetesService } from './services/kubernetes.ts'
import { CredentialsService } from './services/credentials.ts'
import { errorHandler } from './middleware/errorHandler.ts'
import { requestLogger } from './middleware/requestLogger.ts'

const publicDir = resolve(import.meta.dir, '../dist')

let discovery: KubernetesService
let secrets: CredentialsService

const services: RequestHandler = async (_req, res) => {
  discovery ??= new KubernetesService()
  res.json(await discovery.getDashboardItems())
}

const credentials: RequestHandler<{ profile: string }> = async (req, res) => {
  res.set({ 'Cache-Control': 'no-store', Pragma: 'no-cache' })
  secrets ??= new CredentialsService()
  res.json(await secrets.getCredentials(req.params.profile))
}

export function createApp(handlers = { services, credentials }) {
  const app = express()
  app.disable('x-powered-by')
  app.use(requestLogger)
  app.use((_req, res, next) => {
    res.set({
      'X-Content-Type-Options': 'nosniff',
      'X-Frame-Options': 'DENY',
      'Referrer-Policy': 'no-referrer',
      'Content-Security-Policy': "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'",
    })
    next()
  })
  app.get('/healthz', (_req, res) => res.json({ status: 'ok' }))
  app.get('/readyz', (_req, res) => res.json({ status: 'ready' }))
  app.get('/api/events', events)
  app.get('/api/logs/:pod', logs)
  app.get('/api/overview', overview)
  app.get('/api/services', handlers.services)
  app.get('/api/credentials/:profile', handlers.credentials)
  app.use(express.static(publicDir))
  app.use((_req, res) => res.sendFile(resolve(publicDir, 'index.html')))
  app.use(errorHandler)
  return app
}

if (import.meta.main) {
  const { shutdownTelemetry } = await import('./tracing.ts')
  const port = Number(process.env.PORT || 3000)
  const server = createApp().listen(port, () => {
    console.log(JSON.stringify({ event: 'server_started', port }))
  })
  const stop = () => {
    closeStreams()
    server.close(async () => {
      await shutdownTelemetry()
    })
  }
  process.once('SIGTERM', stop)
  process.once('SIGINT', stop)
}
