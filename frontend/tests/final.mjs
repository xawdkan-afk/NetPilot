import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { review } from './review.mjs'

async function shot(page, folder, name, fullPage = true) {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
  })
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    name + ' overflow',
  )
  await page.screenshot({ path: folder + '/' + name + '.png', fullPage, animations: 'disabled' })
}

export async function reports(page, folder, archive = false) {
  page.setDefaultTimeout(12000)
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  const nav = async (name) => {
    if (await page.locator('.menu').isVisible()) await page.locator('.menu').click()
    await page.getByRole('navigation').getByText(name, { exact: true }).click()
  }
  const capture = (name, full = true) => shot(page, folder, name, full)
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const save = async (name, file) => {
    const download = page.waitForEvent('download')
    await btn(name).click()
    await (await download).saveAs(folder + '/' + file)
  }
  if (!archive) {
    await btn('Simulation Lab').click()
    await page.locator('.simulation').waitFor({ state: 'hidden' })
    await capture('overview')
    await page.setViewportSize({ width: 1366, height: 768 })
    await btn('Expand topology').click()
    const modal = page.locator('dialog.present')
    await modal.locator('.stage-events span').first().waitFor()
    await capture('presentation', false)
    if (await btn('Fullscreen').isVisible()) {
      await btn('Fullscreen').click()
      await btn('Exit fullscreen').waitFor()
      await btn('Exit fullscreen').click()
      await btn('Fullscreen').waitFor()
    }
    await modal.getByRole('button', { name: 'Simulation Lab' }).click()
    await modal.getByLabel('Preset').selectOption('Unstable connection')
    await capture('presentation-controls', false)
    await page.keyboard.press('Escape')
    await modal.waitFor({ state: 'hidden' })
    await nav('Monitoring')
    await page.locator('.inspect').waitFor()
    await page.locator('[data-marker=failback]').first().waitFor({ state: 'attached' })
    assert.equal(await page.locator('[data-marker=failback]').count(), 3)
    await page.locator('.plot').first().focus()
    await capture('monitoring')
    await nav('Events')
    await page.locator('.filters > label select').selectOption('failback')
    const detail = page.locator('[data-kind=failback]')
    await detail.locator(':scope > summary').click()
    await detail.getByText(/operator requested/i).waitFor()
    assert(!(await detail.locator('pre').isVisible()))
    await capture('events')
    await detail.locator('.technical summary').click()
    assert.match(await detail.locator('pre').innerText(), /requested_failback/)
    await save('Events CSV', 'filtered.csv')
    const filtered = (await readFile(folder + '/filtered.csv', 'utf8')).trim().split('\r\n')
    assert.equal(filtered.length, 2)
    assert(filtered[1].includes('"failback"'))
  }
  let request
  page.on('request', (r) => {
    if (r.url().includes('/api/reports?')) request = r.url()
  })
  await nav('Reports')
  await page.locator('.report').waitFor()
  if (archive) {
    assert.equal(await page.locator('.report').getAttribute('data-samples'), '0')
    await page.locator('.range select').selectOption('custom')
    await page.locator('[name=start]').fill('2026-12-17T10:23')
    await page.locator('[name=end]').fill('2026-12-17T10:25')
    await btn('Apply').click()
  }
  await page.locator('article .plot').first().waitFor()
  const summary = await (await page.request.get(request)).json()
  const article = page.locator('.report')
  const count = Number(await article.getAttribute('data-samples'))
  const eventCount = Number(await article.getAttribute('data-events'))
  assert.equal(count, summary.wans.primary.samples + summary.wans.backup.samples)
  assert.equal(eventCount, summary.event_count)
  assert.equal(summary.switches, archive ? 0 : 2)
  for (const [name, stats] of Object.entries(summary.wans)) {
    for (const [label, key] of Object.entries({
      'Average RTT': 'mean_rtt_ms',
      'Average loss': 'mean_loss_percent',
      'Minimum RTT': 'min_rtt_ms',
      'Maximum RTT': 'max_rtt_ms',
      down: 'down',
      unknown: 'unknown',
      healthy: 'healthy',
      degraded: 'degraded',
    })) {
      assert.equal(
        parseFloat(await page.locator('[data-stat="' + name + '-' + label + '"]').textContent()),
        Number(stats[key].toFixed(3)),
      )
    }
  }
  console.log('Report', JSON.stringify(summary))
  await writeFile(folder + '/summary.json', JSON.stringify(summary))
  await save('Measurements CSV', 'measurements.csv')
  await save('Events CSV', 'events.csv')
  for (const [file, n] of [
    ['measurements', count],
    ['events', eventCount],
  ]) {
    const fileText = await readFile(folder + '/' + file + '.csv', 'utf8')
    assert.equal(fileText.trim().split('\r\n').length, n + 1)
    assert(!/Bearer |operator.token/i.test(fileText))
  }
  await capture('reports')
  await page.emulateMedia({ media: 'print' })
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  )
  const pdf = await page.pdf({
    path: folder + '/NetPilot.pdf',
    format: 'A4',
    printBackground: true,
    preferCSSPageSize: true,
  })
  const pages = (pdf.toString('latin1').match(/\/Type\s*\/Page\b/g) || []).length
  console.log('A4 pages', pages, 'CSV measurements', count, 'events', eventCount)
  assert.equal(pages, 2)
  await page.emulateMedia({ media: 'screen' })
  await page.locator('.theme').click()
  await page.setViewportSize({ width: 390, height: 844 })
  await capture('reports-mobile')
  if (!archive) {
    await nav('Overview')
    await btn('Simulation Lab').click()
    await page.locator('#simulation select').selectOption('Unstable connection')
    await capture('simulation-mobile')
    await nav('Policy')
    await page.setViewportSize({ width: 320, height: 844 })
    await capture('policy-mobile')
    await btn('Lock').click()
    assert(await btn('Restore defaults').isDisabled())
  }
  assert.deepEqual(errors, [])
}
if (process.argv[3] === 'archive') {
  const dir = '../var/phase5e/recorded'
  await mkdir(dir, { recursive: true })
  await review(process.argv[2], async (browser, url) => {
    const page = await browser.newPage({
      viewport: { width: 1366, height: 780 },
      timezoneId: 'Asia/Karachi',
    })
    await page.goto(url)
    await page.getByText('Online', { exact: true }).waitFor()
    await reports(page, dir, true)
  })
}
