import { review } from './review.mjs'
import { mkdir, writeFile } from 'node:fs/promises'
import { readFileSync, existsSync } from 'node:fs'
import assert from 'node:assert/strict'
const target = process.argv[2]
const live = process.argv[3] === 'live'
const token = readFileSync(0, 'utf8').trim()
const final = process.argv[5] === 'phase5e'
const folder = (final ? '../var/phase5e/' : '../var/phase5d/') + (live ? 'live' : 'fixtures')
await mkdir(folder, { recursive: true })

await review(target, async (browser, url) => {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('dialog', (d) => {
    console.log('Confirm', d.message())
    return d.accept()
  })
  const isAction = (r) => r.url().endsWith('/api/actions') && r.method() === 'POST'
  page.on('request', (r) => {
    if (!isAction(r)) return
    const { id, kind, profile } = r.postDataJSON()
    console.log('POST action', id, kind, JSON.stringify(profile))
  })
  page.on('response', (r) => {
    if (isAction(r.request())) console.log('Action HTTP', r.request().postDataJSON().id, r.status())
  })
  page.on('requestfailed', (r) => {
    if (isAction(r)) console.error('Action transport failure', r.failure()?.errorText)
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const state = async () => (await page.request.get(url + 'api/status')).json()
  async function until(label, predicate, timeout = 35000) {
    const deadline = Date.now() + timeout
    while (Date.now() < deadline) {
      const s = await state()
      if (!s.stale && predicate(s)) {
        console.log(
          label,
          s.round,
          s.active_route,
          s.wans.primary.state,
          s.wans.primary.icmp.mean_rtt_ms,
          s.wans.primary.icmp.loss_percent,
          JSON.stringify(s.simulation),
        )
        return s
      }
      await page.waitForTimeout(250)
    }
    throw Error('Timed out waiting for ' + label)
  }
  async function capture(name) {
    await page.evaluate(() => document.fonts.ready)
    assert(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      name + ' horizontal overflow',
    )
    await page.screenshot({
      path: folder + '/' + name + '.png',
      fullPage: true,
      animations: 'disabled',
    })
  }
  async function action(name, expectedProfile) {
    const controls = () =>
      page.evaluate(() => ({
        round: document.querySelector('.topology > .diagram')?.dataset.round,
        preset: document.querySelector('#simulation select')?.value,
        applyDisabled: document.querySelector('#simulation .save')?.matches(':disabled'),
        feedback: document.querySelector('#simulation .feedback')?.textContent,
      }))
    console.log('Click', name, JSON.stringify(await controls()))
    // Attach both rejection handlers immediately, keeping the click error if it was blocked.
    const [response, click] = await Promise.allSettled([
      page.waitForResponse((r) => isAction(r.request())),
      button(name).click(),
    ])
    if (click.status === 'rejected' || response.status === 'rejected') {
      console.error(
        'Action failed',
        name,
        JSON.stringify(await controls().catch(() => null)),
        errors,
      )
      if (click.status === 'rejected') throw click.reason
      throw response.reason
    }
    const res = response.value
    if (expectedProfile) assert.deepEqual(res.request().postDataJSON().profile, expectedProfile)
    assert.equal(res.status(), 202, await res.text())
    const { id } = await res.json()
    assert.equal(id, res.request().postDataJSON().id)
    const deadline = Date.now() + 25000
    while (Date.now() < deadline) {
      const result = await (await page.request.get(url + 'api/actions/' + id)).json()
      if (!['requested', 'dispatched'].includes(result.outcome)) {
        console.log(name, id, result.outcome)
        assert.equal(result.outcome, 'confirmed', JSON.stringify(result))
        await page
          .locator('.feedback')
          .filter({ hasText: /Action confirmed/ })
          .waitFor({ timeout: 12000 })
        return
      }
      await page.waitForTimeout(250)
    }
    throw Error('Action timeout ' + name)
  }
  async function captureTraffic(route) {
    if (!live) return
    const dir = process.argv[4]
    await writeFile(dir + '/check-' + route, '')
    const deadline = Date.now() + 30000
    while (!existsSync(dir + '/verified-' + route)) {
      if (Date.now() >= deadline) throw Error('Missing packet capture')
      await page.waitForTimeout(150)
    }
  }
  await page.goto(url + '#/policy')
  await page.getByText('Online', { exact: true }).waitFor()
  await page.getByLabel('Operator token').fill(token)
  await button('Unlock').click()
  await button('Lock').waitFor()
  await page.getByLabel('Monitoring interval').fill('2')
  await page.getByLabel('Probe timeout').fill('1')
  await page.getByLabel('Hold-down').fill('8')
  await page.getByLabel('Automatically return to recovered primary').uncheck()
  await page.getByLabel('Count degraded rounds as unhealthy').uncheck()
  const [result] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/api/config') && r.request().method() === 'PUT'),
    button('Save policy').click(),
  ])
  assert.equal(result.status(), 202)
  const saved = await result.json()
  assert.equal(saved.policy.auto_failback, false)
  assert.equal(saved.monitor.interval, 2)
  await until('Applied policy', (s) => s.applied_revision === saved.revision)
  await page.getByText(/Controller applied/).waitFor()
  await capture('policy')
  await page.getByRole('navigation').getByText('Overview').click()
  await button('Simulation Lab').click()
  await button('Apply settings').waitFor()
  await capture('simulation')
  await action('Verify route')
  const delay = page.getByRole('spinbutton', { name: 'Delay (ms)' })
  const loss = page.getByRole('spinbutton', { name: 'Loss (%)' })
  const preset = page.locator('#simulation .preset select')
  if (final) {
    await preset.selectOption('High latency')
    await capture('presets')
  } else await delay.fill('250')
  await action('Apply settings')
  await until(
    'Primary latency',
    (s) => s.wans.primary.icmp.mean_rtt_ms >= 200 && s.wans.primary.state === 'degraded',
  )
  await page.locator('.topology > .diagram .node.primary[data-health=degraded]').waitFor()
  await capture('impairment')
  await action('Remove delay')
  await until('Delay cleared', (s) => s.wans.primary.state === 'healthy')
  if (final) await preset.selectOption('Packet loss')
  else await loss.fill('40')
  await action('Apply settings')
  await until(
    'Measured loss',
    (s) => s.wans.primary.icmp.loss_percent > 0 && s.wans.primary.icmp.loss_percent < 100,
  )
  await action('Remove loss')
  await until('Clean primary', (s) => s.wans.primary.state === 'healthy')
  if (final) await preset.selectOption('Complete outage')
  await action(final ? 'Apply settings' : 'Outage')
  const outage = await until(
    'Primary outage',
    (s) => s.wans.primary.state === 'down' && s.wans.primary.icmp.loss_percent === 100,
  )
  await page
    .locator('.topology > .diagram[data-route=backup] .node.primary[data-health=down]')
    .waitFor({ timeout: 45000 })
  await capture('outage')
  await captureTraffic('backup')
  // Capture can consume the remaining freshness of the failover frame. Wait for
  // a new, still impaired round in the dashboard before staging the restore.
  const afterCapture = await state()
  assert.equal(afterCapture.session, outage.session)
  await page.waitForFunction((round) => {
    const diagram = document.querySelector('.topology > .diagram[data-route=backup]')
    return (
      Number(diagram?.dataset.round) > round &&
      !!diagram.querySelector('.node.primary[data-health=down]')
    )
  }, afterCapture.round)
  const fresh = await state()
  assert.equal(fresh.session, outage.session)
  assert.equal(fresh.simulation?.revision, outage.simulation.revision)
  assert.equal(fresh.simulation.profiles.primary.loss_percent, 100)
  if (final) {
    assert(await page.locator('.topology > .diagram .links:not(.mobile) .primary.failed').count())
    await preset.selectOption('Restore normal')
    if (!live) {
      const dir = process.argv[4]
      await writeFile(dir + '/pause-fixture', '')
      await page.getByText('Stale observations', { exact: true }).first().waitFor({ timeout: 9000 })
      assert.equal(await preset.count(), 0)
      await writeFile(dir + '/resume-fixture', '')
      await preset.waitFor()
      console.log(
        'After stale round:',
        await preset.inputValue(),
        'disabled:',
        await button('Apply settings').isDisabled(),
      )
      assert.equal(await preset.inputValue(), 'Restore normal')
    }
  }
  await action(final ? 'Apply settings' : 'Restore', {
    wan: 'primary',
    revision: outage.simulation.revision,
    delay_ms: 0,
    loss_percent: 0,
  })
  await until('Recovery', (s) => s.active_route === 'backup' && s.healthy_streak?.primary > 0)
  await page
    .locator('.topology > .diagram[data-route=backup] .node.primary[data-health=healthy]')
    .waitFor()
  await capture('recovery')
  await until('Eligible', (s) => s.active_route === 'backup' && s.failback_block === null)
  await action('Request failback')
  await until('Returned', (s) => s.active_route === 'primary')
  await captureTraffic('primary')
  await page.locator('.wan-choices button').last().click()
  await delay.fill('50')
  await action('Apply settings')
  await until('Backup impairment', (s) => s.simulation?.profiles.backup.delay_ms === 50)
  await action('Reset all faults')
  await until(
    'Baseline',
    (s) =>
      s.active_route === 'primary' &&
      s.simulation &&
      Object.values(s.simulation.profiles).every((f) => !f.delay_ms && !f.loss_percent),
  )
  if (final) {
    const { reports } = await import('./final.mjs')
    await reports(page, folder)
    assert.deepEqual(errors, [])
    console.log('PASS dashboard and exports', live ? 'live' : 'isolated synthetic fixtures')
    return
  }
  await page.locator('.theme').click()
  await page.setViewportSize({ width: 390, height: 844 })
  await capture('simulation-mobile')
  await page.locator('.menu').click()
  await page.getByRole('navigation').getByText('Policy').click()
  await page.setViewportSize({ width: 320, height: 844 })
  await capture('policy-mobile')
  await button('Lock').click()
  assert(await button('Restore defaults').isDisabled())
  assert.deepEqual(errors, [])
  console.log('PASS operator workflow', live ? 'live' : 'isolated synthetic fixtures')
})
