import { type Histogram, context, metrics, propagation, SpanKind, SpanStatusCode, trace } from '@opentelemetry/api'
import type { RequestHandler } from 'express'

// Instrument explicitly on Bun. Keep the metric consumed by the Grafana applications dashboard.
export const requestLogger: RequestHandler = (req, res, next) => {
  const startTime = performance.now()
  const parent = propagation.extract(context.active(), req.headers)
  trace.getTracer('dashboard').startActiveSpan(req.method, { kind: SpanKind.SERVER }, parent, span => {
    res.once('close', () => {
      const duration = performance.now() - startTime
      const route = req.route?.path ?? 'static'
      const attributes = { 'http.method': req.method, 'http.route': route, 'http.status_code': res.statusCode }
      span.updateName(`${req.method} ${route}`)
      span.setAttributes(attributes)
      if (res.statusCode >= 500) span.setStatus({ code: SpanStatusCode.ERROR })
      span.end()
      durationHistogram ??= metrics.getMeter('dashboard').createHistogram('http.server.duration', { unit: 'ms' })
      durationHistogram.record(duration, attributes)
      console.log(JSON.stringify({
        timestamp: new Date().toISOString(),
        method: req.method,
        path: req.path,
        status: res.statusCode,
        durationMs: Math.round(duration),
      }))
    })
    next()
  })
}

let durationHistogram: Histogram | undefined
