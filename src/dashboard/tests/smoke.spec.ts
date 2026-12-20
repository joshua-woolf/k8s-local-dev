import { test, expect } from '@playwright/test'

const enabled = new Set((process.env.FEATURES ?? 'core kafka valkey clickhouse').split(' '))

test('dashboard shows its own ready service card', async ({ page }) => {
  await page.goto('/')

  const serviceCard = page.locator('.service-card').filter({ hasText: 'Dashboard' })

  await expect(serviceCard).toBeVisible()
  await expect(serviceCard.locator('.service-name')).toHaveText('Dashboard')
  await expect(serviceCard.locator('.status-ready')).toBeVisible()
  await expect(serviceCard.getByRole('button', { name: 'Reveal credentials' })).toHaveCount(0)
  await expect(serviceCard.getByRole('link', { name: 'https://dashboard.k8s.localhost' })).toBeVisible()
})

test('dashboard shows data tools and host database endpoints', async ({ page }) => {
  await page.goto('/')

  await expect(page.getByText('postgres.k8s.localhost:5432', { exact: true })).toBeVisible()
  for (const [name, url, endpoint] of [
    ['core', 'pgadmin'], ['kafka', 'kafbat', 'kafka.k8s.localhost:9094'],
    ['valkey', 'valkey-ui', 'valkey.k8s.localhost:6379'], ['clickhouse', 'clickhouse', 'clickhouse.k8s.localhost:9000'],
  ]) {
    if (!enabled.has(name)) continue
    await expect(page.getByRole('link', { name: `https://${url}.k8s.localhost` })).toBeVisible()
    if (endpoint) await expect(page.getByText(endpoint, { exact: true })).toBeVisible()
  }
})

test('connection strings are available only while revealed', async ({ page }) => {
  await page.goto('/')
  const card = page.locator('.service-card').filter({ hasText: 'PostgreSQL' }).first()
  await card.getByText('Reveal credentials').click()
  await expect(card.getByText('Copy connection string')).toBeVisible()
  await card.getByText('Hide credentials').click()
  await expect(card.locator('[data-sensitive]')).toHaveCount(0)
})

test('dashboard reveals allowlisted credentials on demand', async ({ page }) => {
  await page.goto('/')

  test.skip(!enabled.has('core'))
  const pgadminCard = page.locator('.service-card').filter({ hasText: 'pgAdmin' })
  await pgadminCard.getByRole('button', { name: 'Reveal credentials' }).click()

  await expect(pgadminCard.getByText('admin@local.dev', { exact: true })).toBeVisible()
  await expect(pgadminCard.locator('[data-sensitive="true"]')).toBeVisible()
  await expect(pgadminCard.locator('.credential-content .copy-button')).toHaveCount(2)
})

test('Valkey Admin automatically connects to the local instance', async ({ page }) => {
  test.skip(!enabled.has('valkey'))
  await page.goto('https://valkey-ui.k8s.localhost')

  await expect(page.getByText('Local Valkey', { exact: true })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText(/Metrics, CPU and Memory Usage for instance/)).toBeVisible()
  await expect(page.getByText('You Have No Connections!')).toHaveCount(0)
})

test('service updates stream and revealed values expire', async ({ page }) => {
  await page.clock.install()
  const stream = page.waitForResponse(response => response.url().endsWith('/api/events'))
  await page.goto('/')
  expect((await stream).headers()['content-type']).toContain('text/event-stream')
  const card = page.locator('.service-card').filter({ hasText: 'PostgreSQL' }).first()
  await card.getByText('Reveal credentials').click()
  await expect(card.getByText('Copy connection string')).toBeVisible()
  await page.clock.fastForward(31000)
  await expect(card.getByText('Reveal credentials')).toBeVisible()
  await expect(card.locator('[data-sensitive]')).toHaveCount(0)
})

test('orders example exposes certificate, telemetry and application logs', async ({ page }) => {
  test.skip(process.env.TEST_ORDERS !== '1')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  const card = page.locator('.service-card').filter({ hasText: 'orders-api' }).first()
  await expect(card.getByText(/TLS expires/)).toBeVisible()
  await expect(card.getByRole('link', { name: 'Traces' })).toHaveAttribute('href', /grafana\.k8s\.localhost\/explore/)
  await card.getByText('Live logs').first().click()
  await expect(page.locator('#log-output')).toContainText('GET /', { timeout: 15000 })
  await page.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(await page.locator("html").evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true)
})
