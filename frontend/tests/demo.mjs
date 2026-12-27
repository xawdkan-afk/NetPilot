// Real preview and loopback API, temporary empty history, no lab or simulated observations.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { launchBrowser } from './review.mjs'

const token = readFileSync(0, 'utf8').trim()
const browser = await launchBrowser()
try {
  const page = await browser.newPage({ reducedMotion: 'reduce' })
  page.setDefaultTimeout(6000)
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', (r) => {
    if (r.status() >= 400) errors.push(r.status() + ' ' + r.url())
  })
  const stream = page.waitForResponse((r) => r.url().endsWith('/api/live') && r.ok())
  await page.goto('http://127.0.0.1:5173/')
  await stream
  await page.getByText('Online', { exact: true }).waitFor()
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 900 })
    for (const name of ['Monitoring', 'Events', 'Policy', 'Reports', 'Overview']) {
      if (width < 500) await page.getByLabel('Toggle navigation').click()
      await page.getByRole('navigation').getByText(name, { exact: true }).click()
      const title = name === 'Overview' ? 'Network overview' : name
      await page.getByRole('heading', { level: 1, name: title }).waitFor()
      if (name === 'Reports') await page.getByText('Print / Save PDF').waitFor()
      if (name === 'Events') await page.getByText(/No matching events/).waitFor()
      if (name === 'Policy') {
        await page.getByLabel('Operator token').fill(token)
        await page.getByRole('button', { name: 'Unlock' }).click()
        await page.getByText('Operator unlocked').waitFor()
        await page.getByRole('button', { name: 'Lock', exact: true }).click()
      }
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name)
    }
    await page.getByLabel('Expand topology').click()
    await page.getByRole('dialog', { name: 'Expanded network topology' }).waitFor()
    const stage = page.getByRole('dialog')
    await stage.getByText('NetPilot', { exact: true }).waitFor()
    assert.match(await stage.locator('.monitor-state').innerText(), /Offline\s+monitoring/)
    assert.equal(await stage.getByText(/^RTT/).count(), 2)
    assert.equal(await stage.getByText(/^Packet loss/).count(), 2)
    assert(
      await stage.evaluate(
        (d) => d.scrollWidth <= d.clientWidth && d.contains(document.activeElement),
      ),
    )
    await page.keyboard.press('Escape')
    await stage.waitFor({ state: 'hidden' })
    if (width === 1440) await page.getByLabel('Switch to light mode').click()
  }
  assert.deepEqual(errors, [])
  console.log(
    'PASS built dashboard, API proxy, SSE, five routes, unlock/lock, expanded view, desktop dark and mobile light',
  )
} finally {
  await browser.close()
}
