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

test('development services are discoverable with scoped credential controls', async ({ page }) => {
  await page.goto('/')
  for (const [feature, host] of [
    ['mailpit', 'mail'], ['garage', 'objects'], ['garage', 's3'], ['authentik', 'auth'],
    ['temporal', 'temporal'], ['litellm', 'ai'], ['argocd', 'argocd'],
    ['hoppscotch', 'api-tools'], ['openbao', 'secrets'],
  ]) {
    if (!enabled.has(feature)) continue
    const link = page.getByRole('link', { name: 'https://' + host + '.k8s.localhost', exact: true })
    const card = page.locator('.service-card').filter({ has: link })
    await expect(card.locator('.status-ready')).toBeVisible()
    const reveal = card.getByRole('button', { name: 'Reveal credentials' })
    if (['s3', 'mail'].includes(host)) {
      await reveal.click()
      await expect(card.locator('[data-sensitive="true"]')).toBeVisible()
      await card.getByRole('button', { name: 'Hide credentials' }).click()
    }
    else await expect(reveal).toHaveCount(0)
  }
  if (enabled.has('nats')) await expect(page.getByText('nats.data.svc.cluster.local:4222', { exact: true })).toBeVisible()
})

test('demo signs in, submits a workflow and closes the session', async ({ page, context }) => {
  test.skip(process.env.ORDERS_DEMO !== '1')
  test.setTimeout(90000)
  const { execFileSync } = await import('node:child_process')
  const target = process.env.KUBE_CONTEXT
  if (!target) throw new Error('KUBE_CONTEXT required')
  const password = Buffer.from(execFileSync('kubectl', [
    '--context', target, '-n', 'data', 'get', 'secret/authentik-developer', '-o', 'jsonpath={.data.password}',
  ], { encoding: 'utf8' }), 'base64').toString()
  const app = 'https://orders-api.k8s.localhost'
  expect((await context.request.post(app + '/orders')).status()).toBe(401)
  expect((await context.request.get(app + '/callback?code=invalid&state=invalid')).status()).toBe(403)
  await page.goto(app + '/login')
  await page.locator('input[name="uidField"], input[autocomplete="username"]').first().fill('developer')
  await page.getByRole('button', { name: 'Log in', exact: true }).click()
  await page.getByPlaceholder('Please enter your password').fill(password)
  await page.getByRole('button', { name: 'Continue', exact: true }).click()
  await page.waitForURL(app + '/me')
  const me = await context.request.get(app + '/me')
  expect((await me.json()).groups).toContain('developers')
  expect((await context.request.post(app + '/orders')).status()).toBe(201)
  await context.request.get(app + '/logout', { maxRedirects: 0 })
  expect((await context.request.get(app + '/me')).status()).toBe(401)
})

test('dashboard launches enabled web apps at their browser routes', async ({ page }) => {
  await page.goto('/')
  const apps = page.getByRole('region', { name: 'Web apps' })
  for (const [feature, name, destination] of [
    ['clickhouse', 'ClickHouse SQL', 'clickhouse.k8s.localhost/play'],
    ['clickhouse', 'ClickHouse dashboard', 'clickhouse.k8s.localhost/dashboard'],
    ['garage', 'Garage Web Admin', 'garage-admin.k8s.localhost/ui/'],
    ['temporal', 'Temporal', 'temporal.k8s.localhost'],
    ['authentik', 'authentik', 'auth.k8s.localhost/if/admin/'],
    ['openbao', 'OpenBao', 'secrets.k8s.localhost/ui/'],
    ['litellm', 'LiteLLM', 'ai.k8s.localhost/ui'],
    ['argocd', 'Argo CD', 'argocd.k8s.localhost'],
    ['hoppscotch', 'Hoppscotch', 'api-tools.k8s.localhost'],
    ['hoppscotch', 'Hoppscotch admin', 'api-tools.k8s.localhost/admin/'],
  ]) {
    if (!enabled.has(feature)) continue
    const link = apps.getByRole('link', { name, exact: true })
    await expect(link).toHaveAttribute('href', 'https://' + destination)
    const browser = await page.context().newPage()
    const response = await browser.goto('https://' + destination, { waitUntil: 'domcontentloaded' })
    expect(response?.ok(), name).toBe(true)
    expect(response?.headers()['content-type'], name).toContain('text/html')
    await browser.close()
  }
})
