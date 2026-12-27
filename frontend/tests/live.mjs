// Read-only browser witness. No operator token or control requests.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { review } from './review.mjs'

const target = process.argv[2]
const fixture = target === '--fixture' ? await import('./stream-fixture.mjs') : null
const dir = '../var/phase5b/' + (fixture ? 'fixtures' : 'live')
await mkdir(dir, { recursive: true })
try {
  await review(fixture?.url ?? target, async (browser, url) => {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } })
    const errors = []
    page.on('pageerror', (error) => errors.push(String(error)))
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Network.enable')
    const rounds = []
    cdp.on('Network.eventSourceMessageReceived', (event) => {
      if (event.eventName === 'status') rounds.push(JSON.parse(event.data))
    })
    const connected = page.waitForResponse(
      (r) => r.url().endsWith('/api/live') && r.status() === 200,
    )
    await page.goto(url)
    await connected
    const firstFrame = onceFrame()
    function onceFrame() {
      if (rounds.length) return Promise.resolve()
      return new Promise((resolve, reject) => {
        const deadline = setTimeout(() => reject(Error('No initial SSE status')), 5000)
        cdp.once('Network.eventSourceMessageReceived', () => {
          clearTimeout(deadline)
          resolve()
        })
      })
    }
    await firstFrame
    const diagram = page.locator('section.topology > .diagram')
    const progress = page.locator('section.topology > .progress')
    let previous = 0
    let session
    for (const [name, route, primary] of [
      ['primary', 'primary', 'healthy'],
      ['outage', 'primary', 'down'],
      ['backup', 'backup', 'down'],
      ['recovery', 'backup', 'healthy'],
      ['returned', 'primary', 'healthy'],
    ]) {
      fixture?.send(route, primary)
      const expected = diagram.and(
        page.locator(
          '[data-route="' +
            route +
            '"]:has(.node.primary[data-health="' +
            primary +
            '"]):has(.node.backup[data-health="healthy"])',
        ),
      )
      await expected.waitFor({ timeout: 45000 })

      const round = Number(await expected.getAttribute('data-round'))
      session ??= await expected.getAttribute('data-session')
      assert(round > previous)
      previous = round
      const frame = rounds.find((f) => f.session === session && f.round === round && !f.stale)
      assert(
        frame && frame.active_route === route && frame.wans.primary.state === primary,
        'Expected matching live SSE frame for ' + name,
      )
      const packets = diagram.locator('.links:not(.mobile) .packet')
      assert.equal(await packets.count(), name === 'outage' ? 0 : 2)
      if (name !== 'outage') {
        assert.equal(
          await packets.first().evaluate((el) => getComputedStyle(el).animationName),
          'travel',
        )
        assert.equal(await packets.and(page.locator('.' + route)).count(), 2)
      }
      if (name === 'outage' || name === 'recovery') {
        const text = await progress.innerText()
        const count =
          name === 'outage' ? frame.unhealthy_streak.primary : frame.healthy_streak.primary
        const threshold = name === 'outage' ? frame.policy.failures : frame.policy.recovery
        assert(count > 0 && text.includes(Math.min(count, threshold) + ' / ' + threshold))
        assert(text.includes(Math.ceil(frame.hold_remaining_s * 10) / 10 + ' s'))
      }
      console.log('Dashboard', name, session, round, route, primary, await progress.innerText())
      await page.screenshot({ path: dir + '/' + name + '.png', fullPage: true })
    }
    if (fixture) {
      await page.emulateMedia({ reducedMotion: 'reduce' })
      assert.equal(
        await diagram
          .locator('.packet')
          .first()
          .evaluate((el) => getComputedStyle(el).animationName),
        'none',
      )
      await page.locator('.theme').click()
      await page.setViewportSize({ width: 390, height: 844 })
      await page.getByLabel('Expand topology').click()
      const expanded = page.getByRole('dialog', { name: 'Expanded network topology' })
      await expanded.locator('.node.primary').click()
      await page
        .getByRole('dialog', { name: 'Device details' })
        .getByText('Router interface')
        .waitFor()
      await page.screenshot({ path: dir + '/details.png' })
      await page.keyboard.press('Escape')
      await page.screenshot({ path: dir + '/expanded.png' })
      await page.keyboard.press('Escape')
      fixture.send(null, 'unknown')
      await diagram.locator('.primary[data-health="unknown"]').waitFor()
      assert.equal(await diagram.locator('.packet').count(), 0)
      fixture.disconnect()
      await page.locator('section.topology > .summary .offline').waitFor()
      assert.equal(await diagram.locator('.selected').count(), 0)
    }
    assert.deepEqual(errors, [])
    console.log('PASS dashboard ' + (fixture ? 'fixtures' : 'live SSE and confirmed routes'))
  })
} finally {
  fixture?.close()
}
