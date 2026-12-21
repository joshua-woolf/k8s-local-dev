import { expect, test } from '@playwright/test'
import type { Service } from '../api'

const dashboard: Service = {
  id: 'ingress:dashboard/dashboard', category: 'Applications', name: 'Dashboard',
  type: 'http', namespace: 'dashboard', resourceName: 'dashboard', status: 'ready',
  description: 'Local cluster services and readiness', credentialProfile: 'none', hasCredentials: false,
  urls: ['https://dashboard.k8s.localhost'], connections: [],
  certificate: { ready: true, expires: '2030-12-20T00:00:00Z' },
}
const services: Service[] = [
  dashboard,
  {
    ...dashboard, id: 'ingress:applications/orders-api', name: 'orders-api', namespace: 'applications',
    resourceName: 'orders-api', description: 'Local application', urls: ['https://orders-api.k8s.localhost'],
    status: 'unavailable', reason: 'ImagePullBackOff', logs: ['orders-api-1'], credentialProfile: null,
  },
  {
    id: 'service:data/postgres-rw', category: 'Data', name: 'PostgreSQL', type: 'service',
    namespace: 'data', resourceName: 'postgres-rw', status: 'ready', credentialProfile: 'postgres', hasCredentials: true,
    description: 'Single-node PostgreSQL development database',
    urls: [], connections: [{ label: 'POSTGRESQL', endpoint: 'postgres.k8s.localhost:5432' }],
  },
  {
    ...dashboard, id: 'ingress:observability/grafana', category: 'Observability', name: 'Grafana',
    namespace: 'observability', resourceName: 'grafana', urls: ['https://grafana.k8s.localhost'],
    description: 'Logs, metrics, traces, and profiles', credentialProfile: 'grafana',
  },
]

test.beforeEach(async ({ page }) => {
  await page.route('**/api/services', route => route.fulfill({ json: services }))
  await page.route('**/api/events', route => route.fulfill({ contentType: 'text/event-stream', body: 'data: refresh\n\n' }))
  await page.route('**/api/overview', route => route.fulfill({
    json: { context: 'kind-local-dev', metrics: { cpu: 27, memory: 61, storage: 43 } },
  }))
})

test('search, readiness filters, metrics and theme persistence', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText('61%')).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(4)
  await page.getByRole('button', { name: 'Not ready' }).click()
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByText('ImagePullBackOff')).toBeVisible()
  await page.getByRole('searchbox').fill('5432')
  await page.getByRole('button', { name: 'Ready', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.getByText('PostgreSQL', { exact: true }).first()).toBeVisible()
  await page.getByRole('searchbox').fill('missing')
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(page.getByRole('article')).toHaveCount(4)
  await page.getByRole('button', { name: 'Toggle colour theme' }).click()
  await page.reload()
  await expect(page.locator('html')).toHaveClass(/dark/)
})

test('credentials are fetched on demand and cleared on timeout and tab hide', async ({ page }) => {
  let requests = 0
  await page.route('**/api/credentials/postgres', route => {
    requests++
    return route.fulfill({ json: { profile: 'postgres', fields: [
      { label: 'Username', value: 'app', sensitive: false },
      { label: 'Password', value: 'test-only', sensitive: true },
    ] } })
  })
  const clipboard: string[] = []
  await page.exposeFunction('recordCopy', (value: string) => clipboard.push(value))
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: Reflect.get(window, 'recordCopy') },
    })
  })
  await page.clock.install()
  await page.goto('/')
  const card = page.getByRole('article').filter({ hasText: 'postgres-rw' })
  const reveal = card.getByRole('button', { name: 'Reveal credentials' })
  await expect(page.getByRole('button', { name: 'Reveal credentials' })).toHaveCount(1)
  await expect(reveal).toBeVisible()
  expect(requests).toBe(0)
  await reveal.click()
  await expect(card.getByText('test-only')).toBeVisible()
  await card.getByRole('button', { name: 'Copy connection string' }).click()
  await expect.poll(() => clipboard).toEqual(['postgresql://app:test-only@postgres.k8s.localhost:5432/app'])
  await page.clock.fastForward(31000)
  await expect(card.getByText('test-only')).toHaveCount(0)
  await reveal.click()
  await expect(card.getByText('test-only')).toBeVisible()
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { value: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect(reveal).toBeVisible()
  await expect(card.getByText('test-only')).toHaveCount(0)
})

test('mobile layout, Grafana links and log viewer', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 })
  await page.route('**/api/logs/orders-api-1', route => route.fulfill({ body: 'GET /orders' }))
  await page.goto('/')
  await expect(page.getByRole('link', { name: 'Traces' }).first()).toHaveAttribute('href', /grafana\.k8s\.localhost\/explore/)
  await page.getByRole('button', { name: 'Live logs' }).click()
  await expect(page.getByRole('dialog')).toContainText('GET /orders')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('recovers from a discovery error without requiring metrics', async ({ page }) => {
  await page.route('**/api/overview', route => route.fulfill({ json: { metrics: {}, context: 'kind-minimal' } }))
  await page.route('**/api/events', route => route.fulfill({ status: 204 }))
  await page.route('**/api/services', route => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('503')
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(page.getByRole('article')).toHaveCount(4)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Cluster usage' })).toHaveCount(0)
  await expect(page.getByText('kind-minimal')).toBeVisible()
})

test('web apps use ready backends and keep available apps out of service counts', async ({ page }) => {
  const app = (host: string, status: Service['status']): Service => ({
    ...dashboard, id: 'ingress:data/' + host, name: host, namespace: 'data', resourceName: host,
    urls: ['https://' + host + '.k8s.localhost'], status,
  })
  await page.route('**/api/services', route => route.fulfill({
    json: [...services, app('clickhouse', 'ready'), app('ai', 'unavailable'), app('api-tools', 'ready')],
  }))
  await page.goto('/')
  await expect(page.getByText(/7 services · 5 ready/)).toBeVisible()
  const apps = page.getByRole('region', { name: 'Web apps' })
  await expect(apps.getByRole('link', { name: 'ClickHouse SQL' })).toHaveAttribute('href', 'https://clickhouse.k8s.localhost/play')
  await expect(apps.getByRole('link', { name: 'Hoppscotch admin' })).toHaveAttribute('href', 'https://api-tools.k8s.localhost/admin/')
  await expect(apps.getByText('LiteLLM')).toHaveCount(0)
  await expect(apps.getByRole('button', { name: /Hoppscotch/ })).toHaveCount(0)
  await page.getByRole('searchbox').fill('openbao')
  await expect(apps.getByRole('button', { name: /OpenBao/ })).toBeVisible()
  await expect(page.getByText('No matching services.')).toHaveCount(0)
  await page.getByRole('button', { name: 'Not ready' }).click()
  await expect(apps).toHaveCount(0)
})

test('enable commands target the selected cluster and include prerequisites', async ({ page }) => {
  const clipboard: string[] = []
  await page.exposeFunction('recordCopy', (value: string) => clipboard.push(value))
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: Reflect.get(window, 'recordCopy') } })
  })
  await page.route('**/api/overview', route => route.fulfill({ json: { metrics: {}, context: 'kind-test' } }))
  await page.goto('/')
  await page.getByRole('button', { name: 'Copy enable command for Hoppscotch' }).click()
  await expect.poll(() => clipboard).toEqual([
    'make enable SERVICE=mailpit CLUSTER_NAME=test KUBE_CONTEXT=kind-test && make enable SERVICE=hoppscotch CLUSTER_NAME=test KUBE_CONTEXT=kind-test',
  ])
})
