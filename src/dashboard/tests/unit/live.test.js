import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import test from 'node:test'
import { Changes } from '../../server/services/live.js'

test('tabs share watches and receive only invalidations', async () => {
  const controllers = []
  const changes = new Changes({ watch: async () => {
    const controller = new AbortController()
    controllers.push(controller)
    return controller
  } })
  const writes = []
  for (let i = 0; i < 2; i++) {
    const response = Object.assign(new EventEmitter(), {
      set() {}, write(value) { writes.push(value) }, end() {},
    })
    changes.subscribe(response)
  }
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(controllers.length, 5)
  assert.deepEqual(writes, ['data: refresh\n\n', 'data: refresh\n\n'])
  changes.close()
  assert.ok(controllers.every(controller => controller.signal.aborted))
})
