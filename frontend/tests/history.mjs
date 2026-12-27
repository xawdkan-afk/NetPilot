import { review } from './review.mjs'
import { mkdir } from 'node:fs/promises'
import assert from 'node:assert/strict'
const fixture = process.argv[3] === '--fixture'
const dir = '../var/phase5c/' + (fixture ? 'fixtures' : 'live')
await mkdir(dir, { recursive: true })
await review(process.argv[2], async (browser, url) => {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1040 } })
  const errors = []
  let subscriptions = 0
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('request', (r) => {
    if (r.url().endsWith('/api/live')) subscriptions++
  })
  async function capture(name) {
    await page.evaluate(() => document.fonts.ready)
    assert(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      name + ' overflow',
    )
    await page.screenshot({ path: dir + '/' + name + '.png', fullPage: true })
  }
  async function navigate(name) {
    if (await page.locator('.menu').isVisible()) await page.locator('.menu').click()
    await page.getByRole('navigation').getByText(name, { exact: true }).click()
  }
  await page.goto(url)
  if (!fixture) {
    await page
      .locator('section.topology > .diagram .node.backup[data-health=degraded]')
      .waitFor({ timeout: 75000 })
    console.log('Verified delayed backup via SSE')
    await page.locator('section.topology > .diagram[data-route=backup]').waitFor({ timeout: 60000 })
  }
  await page.locator('[data-marker=failover]').first().waitFor({ state: 'attached' })
  await page.getByRole('button', { name: 'Packet loss' }).click()
  await page.getByText('Packet loss · %').waitFor()
  const loss = page.locator('[data-field=loss_percent]')
  await page.locator('[data-field=loss_percent][data-peak="100"]').waitFor()
  console.log(
    'Outage measured at 100% loss across chart of',
    await loss.getAttribute('data-points'),
    'observations',
  )
  await capture('overview')
  await navigate('Monitoring')
  await page.locator('.inspect').waitFor()
  await page
    .locator('[data-marker=failback]')
    .first()
    .waitFor({ state: 'attached', timeout: 45000 })
  assert.equal(await page.locator('.plot').count(), 3)
  for (const kind of ['failover', 'failback'])
    assert.equal(await page.locator('[data-marker=' + kind + ']').count(), 3)
  const latency = page.locator('[data-field=mean_rtt_ms]')
  assert(Number(await latency.getAttribute('data-peak')) >= 150)
  assert(Number(await latency.getAttribute('data-missing')) > 0)
  console.log(
    'Measured latency peak (ms)',
    await latency.getAttribute('data-peak'),
    'unavailable RTT count',
    await latency.getAttribute('data-missing'),
  )
  await page.locator('.plot').first().focus()
  await page.keyboard.press('ArrowLeft')
  await page.getByRole('tooltip').waitFor()
  await page.keyboard.press('Escape')
  await capture('monitoring')
  await navigate('Events')
  await page.locator('[data-kind=failover]').first().waitFor()
  await page.locator('[data-kind=failback] summary').first().click()
  await capture('events')
  await page.locator('.filters > label select').selectOption('failover')
  await page.locator('[data-kind=failback]').waitFor({ state: 'detached' })
  await page.locator('[data-kind=failover]').waitFor()
  assert.equal(await page.locator('.events > details').count(), 1)
  if (fixture) {
    await page.locator('.filters > label select').selectOption('')
    await page.getByText('Older').click()
    await page.getByText('Page 2').waitFor()
    await page.locator('details').first().waitFor()
    await page.getByText('Newer').click()
    await page.locator('.theme').click()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.locator('details').first().waitFor()
    await capture('events-mobile')
    await navigate('Monitoring')
    await page.locator('.inspect').waitFor()
    await capture('monitoring-mobile')
    await page.setViewportSize({ width: 320, height: 844 })
    await page.getByLabel('Time range').selectOption('custom')
    await capture('custom-small')
    await navigate('Overview')
    await page.locator('.plot').waitFor()
    await capture('overview-small')
  }
  assert.equal(subscriptions, 1)
  assert.deepEqual(errors, [])
  console.log(
    'PASS ' +
      (fixture ? 'isolated fixtures' : 'live dashboard') +
      ' charts, markers, event details, filters and single subscription',
  )
})
