import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { PolicyPage, Simulation } from './Controls'
import { useOperator } from './operator'
import type { Status } from './status'

const preset = { delay_ms: 0, loss_percent: 0 }
const data: Status = {
  controller: 'running',
  laboratory: 'connected',
  active_route: 'primary',
  session: 'test',
  stale: false,
  observed_at: null,
  round: 1,
  interval_s: 5,
  policy: null,
  healthy_streak: null,
  unhealthy_streak: null,
  backup_qualified: null,
  hold_remaining_s: null,
  wans: {},
  saved_revision: 'one',
  applied_revision: 'one',
  failback_block: 'Backup must be active',
  simulation: { revision: 7, profiles: { primary: preset, backup: preset } },
}
const settings = {
  revision: 'one',
  monitor: { interval: 5, timeout: 2, latency_ms: 150, loss_percent: 20 },
  policy: {
    failures: 3,
    eligible: 3,
    recovery: 6,
    hold_down: 30,
    auto_failback: true,
    degraded_unhealthy: true,
  },
}
const requests = vi.fn()
function Test({ policy = false, status = data }: { policy?: boolean; status?: Status }) {
  const op = useOperator(status, true)
  return policy ? <PolicyPage op={op} /> : <Simulation op={op} />
}
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement
async function unlock() {
  fireEvent.change(screen.getByLabelText('Operator token'), { target: { value: 'fixture-only' } })
  fireEvent.click(button('Unlock'))
  await screen.findByText('Operator unlocked')
}
beforeEach(() => {
  vi.stubGlobal(
    'confirm',
    vi.fn(() => true),
  )
  requests.mockReset().mockImplementation(async (path: string) => {
    if (path === '/api/config')
      return Response.json({
        requested: settings,
        defaults: settings,
        observed: settings,
        applied: true,
      })
    if (path === '/api/operator') return Response.json({ authenticated: true })
    return Response.json({ outcome: 'requested' })
  })
  vi.stubGlobal('fetch', requests)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
test('locked, stale and unavailable controls stay disabled', async () => {
  const view = render(<Test />)
  expect(button('Outage').matches(':disabled')).toBe(true)
  await unlock()
  expect(button('Outage').matches(':disabled')).toBe(false)
  expect(button('Request failback').disabled).toBe(true)
  view.rerender(<Test status={{ ...data, stale: true }} />)
  expect(button('Outage').matches(':disabled')).toBe(true)
  view.rerender(<Test status={{ ...data, simulation: null, controller: 'offline' }} />)
  expect(button('Verify route').disabled).toBe(true)
  expect(screen.getByText(/Simulation unavailable/)).toBeTruthy()
})
test('editing or cancelling never sends a command, and accepted stays pending until confirmed', async () => {
  const view = render(<Test />)
  await unlock()
  const slider = screen.getByLabelText('Delay (ms) slider')
  fireEvent.change(slider, { target: { value: '275' } })
  expect((screen.getByLabelText('Delay (ms)') as HTMLInputElement).value).toBe('275')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  fireEvent.click(button('Apply settings'))
  expect(requests.mock.calls.some(([url]) => url === '/api/actions')).toBe(false)
  fireEvent.click(button('Apply settings'))
  await screen.findByText('Operator action pending')
  expect(button('Outage').matches(':disabled')).toBe(true)
  const post = requests.mock.calls.find(([url]) => url === '/api/actions')![1]
  expect(post.headers.Authorization).toBe('Bearer fixture-only')
  expect(post.headers['X-NetPilot-Session']).toBe('test')
  expect(JSON.parse(post.body).profile).toEqual({
    ...preset,
    wan: 'primary',
    revision: 7,
    delay_ms: 275,
  })
  expect(screen.queryByText(/Action confirmed/)).toBeNull()
  requests.mockResolvedValueOnce(Response.json({ kind: 'simulate', outcome: 'confirmed' }))
  view.rerender(<Test status={{ ...data, latest_event_id: 9 }} />)
  await screen.findByText(/Action confirmed/)
})
test('policy edits cancel and stale revisions require reloading', async () => {
  const view = render(<Test policy />)
  await unlock()
  const field = () => screen.getByLabelText('Primary recovery') as HTMLInputElement
  fireEvent.change(field(), { target: { value: '8' } })
  fireEvent.click(button('Cancel'))
  expect(field().value).toBe('6')
  fireEvent.change(field(), { target: { value: '8' } })
  requests.mockResolvedValueOnce(
    Response.json({ requested: { ...settings, revision: 'new' }, defaults: settings }),
  )
  view.rerender(<Test policy status={{ ...data, saved_revision: 'new' }} />)
  await screen.findByText(/Saved revision changed/)
  expect(field().value).toBe('8')
  expect(button('Save policy').disabled).toBe(true)
  fireEvent.click(button('Cancel'))
  await waitFor(() => expect(field().value).toBe('6'))
})

test('presets stage exact values, confirm once and retain controller authority', async () => {
  render(<Test />)
  await unlock()
  const presets = screen.getByRole('combobox', { name: 'Preset' })
  for (const [name, delay, loss] of [
    ['High latency', 250, 0],
    ['Packet loss', 0, 40],
    ['Complete outage', 0, 100],
    ['Restore normal', 0, 0],
    ['Unstable connection', 150, 20],
  ] as const) {
    fireEvent.change(presets, { target: { value: name } })
    expect((screen.getByLabelText('Delay (ms)') as HTMLInputElement).valueAsNumber).toBe(delay)
    expect((screen.getByLabelText('Loss (%)') as HTMLInputElement).valueAsNumber).toBe(loss)
  }
  expect(requests.mock.calls.some(([path]) => path === '/api/actions')).toBe(false)
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  fireEvent.click(button('Apply settings'))
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('150 ms delay and 20% loss'))
  expect(requests.mock.calls.some(([path]) => path === '/api/actions')).toBe(false)
  expect(screen.getByRole('switch', { name: /Automatic failback/ }).getAttribute('type')).toBe(
    'checkbox',
  )
})

const outage: Status = {
  ...data,
  active_route: 'backup',
  simulation: {
    revision: 5,
    profiles: { primary: { ...preset, loss_percent: 100 }, backup: preset },
  },
}
const stale: Status = {
  ...outage,
  active_route: null,
  simulation: null,
  stale: true,
  controller: 'stale',
}
const restore = () =>
  fireEvent.change(screen.getByRole('combobox', { name: 'Preset' }), {
    target: { value: 'Restore normal' },
  })
const actions = () => requests.mock.calls.filter(([url]) => url === '/api/actions')

test('a stale round hides controls without losing a same-revision restore or sending it', async () => {
  const view = render(<Test status={outage} />)
  await unlock()
  restore()
  expect(button('Apply settings').matches(':disabled')).toBe(false)
  view.rerender(<Test status={stale} />)
  expect(screen.queryByRole('button', { name: 'Apply settings' })).toBeNull()
  expect(button('Verify route').disabled).toBe(true)
  view.rerender(<Test status={{ ...outage, round: 2 }} />)
  expect(actions()).toHaveLength(0)
  expect(button('Apply settings').matches(':disabled')).toBe(false)
  fireEvent.click(button('Apply settings'))
  await screen.findByText('Operator action pending')
  expect(actions()).toHaveLength(1)
  expect(JSON.parse(actions()[0][1].body).profile).toEqual({
    ...preset,
    wan: 'primary',
    revision: 5,
  })
})

test('a restore draft cannot cross WAN, session or applied revision changes', async () => {
  const view = render(<Test status={outage} />)
  await unlock()
  restore()
  fireEvent.click(screen.getByRole('button', { name: /^Backup WAN/ }))
  fireEvent.click(screen.getByRole('button', { name: /^Primary WAN/ }))
  expect(button('Apply settings').disabled).toBe(true)
  for (const next of [
    { ...outage, session: 'replacement' },
    { ...outage, simulation: { ...outage.simulation!, revision: 6 } },
  ]) {
    view.rerender(<Test status={outage} />)
    restore()
    view.rerender(<Test status={stale} />)
    view.rerender(<Test status={next} />)
    expect(button('Apply settings').disabled).toBe(true)
    expect((screen.getByLabelText('Loss (%)') as HTMLInputElement).value).toBe('100')
  }
  expect(actions()).toHaveLength(0)
})
