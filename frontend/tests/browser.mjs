import { review } from './review.mjs'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
await mkdir('../var/phase5b', { recursive: true })
await review(process.argv[2] ?? 'http://127.0.0.1:8000', async (b, url) => {
  const page = await b.newPage({ reducedMotion: 'reduce', hasTouch: true })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  const stream = page.waitForResponse((r) => r.url().endsWith('/api/live') && r.status() === 200)
  await page.goto(url)
  await stream

  await page.getByText('Online', { exact: true }).waitFor({ timeout: 5000 })
  await page.evaluate(() => document.fonts.ready)
  for (const mode of ['dark', 'light']) {
    if (mode === 'light') {
      await page.locator('.theme').click()
      await page.reload()
      await page.getByText('Online', { exact: true }).waitFor()
    }
    assert.equal(await page.locator('html').getAttribute('data-theme'), mode)
    for (const width of [1440, 1024, 768, 390, 320]) {
      await page.setViewportSize({ width, height: width > 1000 ? 960 : 844 })
      await page.evaluate(() => document.fonts.ready)
      console.log(
        width,
        mode,
        await page.evaluate(() => [
          document.documentElement.scrollWidth,
          document.body.scrollHeight,
        ]),
      )
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      if ([1440, 390].includes(width))
        await page.screenshot({
          path: '../var/phase5b/' + mode + '-' + width + '.png',
          fullPage: true,
        })
    }
  }
  for (const node of await page.locator('section.topology > .diagram .node').all()) {
    await node.tap()
    await page.getByRole('dialog', { name: 'Device details' }).getByText('Configured IP').waitFor()
    await page.keyboard.press('Escape')
  }
  await page.locator('.menu').click()
  await page.getByRole('navigation').getByText('Policy').click()
  await page.getByRole('heading', { name: 'Policy' }).waitFor()
  await page.locator('.brand').click()
  await page.getByLabel('Expand topology').click()
  const expanded = page.getByRole('dialog', { name: 'Expanded network topology' })
  await expanded.locator('.node.primary').focus()
  await page.keyboard.press('Enter')
  await page.getByRole('dialog', { name: 'Device details' }).waitFor()
  await page.keyboard.press('Escape')
  assert(await expanded.isVisible())
  await page.keyboard.press('Escape')
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  await page.route('**/api/status', (route) => route.abort())
  await page.reload()
  await page.getByText(/Backend offline/).waitFor()
  await page.unroute('**/api/status')
  await page.getByText('Online', { exact: true }).waitFor({ timeout: 10000 })
  assert.deepEqual(errors, [])
  console.log('Pass')
})
