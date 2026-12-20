import assert from 'node:assert/strict'
import { test, onTestFinished } from 'bun:test'
import { createApp } from '../../server/server.ts'

test('serves health, API, and browser security headers', async () => {
  const app = createApp({
    services: (_req, res) => res.json([{ name: 'Dashboard' }]),
    credentials: (req, res) => {
      res.setHeader('Cache-Control', 'no-store')
      res.json({ profile: req.params.profile })
    },
  })
  const server = app.listen(0, '127.0.0.1')
  onTestFinished(() => { server.close() })
  const address = server.address()
  assert.ok(address && typeof address !== 'string')
  const { port } = address

  const healthResponse = await fetch(`http://127.0.0.1:${port}/healthz`)
  const apiResponse = await fetch(`http://127.0.0.1:${port}/api/services`)
  const credentialsResponse = await fetch(`http://127.0.0.1:${port}/api/credentials/postgres`)

  assert.equal(healthResponse.status, 200)
  assert.equal(healthResponse.headers.get('x-frame-options'), 'DENY')
  assert.deepEqual(await apiResponse.json(), [{ name: 'Dashboard' }])
  assert.equal(credentialsResponse.headers.get('cache-control'), 'no-store')
  assert.deepEqual(await credentialsResponse.json(), { profile: 'postgres' })
})
