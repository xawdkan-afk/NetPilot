import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from './App'
import { readStatus, subscribe } from './status'

const offlineLab = {
  controller: 'offline',
  laboratory: 'absent',
  stale: true,
  active_route: null,
  wans: {},
  observed_at: null,
  session: null,
  round: null,
  interval_s: null,
}
const sample = {
  state: 'healthy',
  interface: 'r-w1',
  target: '10.77.1.2',
  completed_at: '2026-12-20T12:00:00Z',
  reasons: [],
  icmp: { status: 'ok', mean_rtt_ms: 12.3, loss_percent: null },
  dns: { status: 'ok' },
  http: { status: 'ok' },
}
const live = {
  ...offlineLab,
  controller: 'running',
  laboratory: 'connected',
  active_route: 'backup',
  observed_at: sample.completed_at,
  stale: false,
  session: 'A',
  round: 7,
  interval_s: 2,
  wans: { primary: sample, backup: sample },
  policy: { eligible: 4, failures: 5, recovery: 9 },
  backup_qualified: true,
  healthy_streak: { primary: 3, backup: 7 },
  unhealthy_streak: { primary: 0, backup: 2 },
  hold_remaining_s: 1.25,
}
const streams: Stream[] = []
class Stream extends EventTarget {
  close = vi.fn()
  onerror?: () => void
  constructor() {
    super()
    streams.push(this)
  }
  send(value: unknown) {
    this.dispatchEvent(new MessageEvent('status', { data: JSON.stringify(value) }))
  }
}
const api = vi.fn()
beforeEach(() => {
  streams.length = 0
  vi.stubGlobal('EventSource', Stream)
  vi.stubGlobal('fetch', (url: string, init: RequestInit) =>
    url === '/api/status'
      ? api(url, init)
      : Promise.resolve(Response.json({ wans: {}, items: [], next_cursor: null })),
  )
  vi.stubGlobal('scrollTo', vi.fn())
  history.replaceState({}, '', '/')
  localStorage.clear()
  api.mockReset().mockImplementation(async () => Response.json(offlineLab))
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('available API distinguishes offline controller and absent lab', async () => {
  render(<App />)
  expect(await screen.findByText('Online')).toBeTruthy()
  expect(screen.getAllByText('Not set up').length).toBeGreaterThan(0)
  expect(screen.getAllByText('Offline').length).toBeGreaterThan(0)
  expect(api).toHaveBeenCalledWith('/api/status', expect.objectContaining({ credentials: 'omit' }))
})
test('default theme, persistence and mobile navigation', async () => {
  const view = render(<App />)
  await screen.findByText('Online')
  expect(document.documentElement.dataset.theme).toBe('dark')
  fireEvent.click(screen.getByLabelText('Switch to light mode'))
  view.unmount()
  render(<App />)
  await screen.findByText('Online')
  expect(document.documentElement.dataset.theme).toBe('light')
  for (const page of ['Monitoring', 'Policy', 'Events', 'Reports', 'Overview']) {
    fireEvent.click(screen.getByLabelText('Toggle navigation'))
    fireEvent.click(
      screen.getByRole('navigation').querySelector('a[href="#/' + page.toLowerCase() + '"]')!,
    )
    await screen.findByRole('heading', { name: page === 'Overview' ? 'Network overview' : page })
    expect(screen.getByLabelText('Toggle navigation').getAttribute('aria-expanded')).toBe('false')
  }
})
test('failed request, retry and recovery', async () => {
  api.mockRejectedValueOnce(new TypeError('offline'))
  render(<App />)
  await screen.findByText(/Backend offline/)
  fireEvent.click(screen.getByText('Refresh'))
  await screen.findByText('Online')
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2))
})
test('rejects HTTP failures and invalid payloads', async () => {
  for (const response of [
    new Response('', { status: 503 }),
    Response.json({ controller: 'running' }),
  ]) {
    api.mockResolvedValueOnce(response)
    await expect(readStatus(new AbortController().signal)).rejects.toThrow()
  }
})
test('stale response removes previous route and metrics, preserving nulls', async () => {
  api
    .mockResolvedValueOnce(Response.json(live))
    .mockResolvedValueOnce(Response.json({ ...live, stale: true }))
  const { container } = render(<App />)
  await screen.findAllByText('12.3')
  expect(container.querySelector('.backup.selected')).toBeTruthy()
  expect(screen.queryByText('0')).toBeNull()
  fireEvent.click(screen.getByText('Refresh'))
  await screen.findByText(/Stale observations/)
  expect(container.querySelector('.selected')).toBeNull()
  expect(screen.queryByText('12.3')).toBeNull()
})

test('both topology views cap completed streaks at the effective thresholds', async () => {
  api.mockResolvedValueOnce(
    Response.json({
      ...live,
      policy: { ...live.policy, eligible: 3 },
      healthy_streak: { primary: 11, backup: 12 },
    }),
  )
  render(<App />)
  await screen.findByText('Online')
  expect(screen.getAllByText('3 / 3')).toHaveLength(2)
  expect(screen.getAllByText('9 / 9')).toHaveLength(2)
  expect(screen.getAllByText('Qualified')).toHaveLength(2)
  act(() =>
    streams[0].send({
      ...live,
      round: 8,
      unhealthy_streak: { primary: 0, backup: 8 },
    }),
  )
  expect(screen.getAllByText('5 / 5')).toHaveLength(2)
  expect(screen.getAllByText('3 / 9')).toHaveLength(2)
})

test('only current confirmed routes animate, with effective policy and null-safe measurements', async () => {
  api.mockResolvedValueOnce(Response.json(live))
  const { container, unmount } = render(<App />)
  await screen.findByText('Online')
  const flow = () => container.querySelector('.packet')
  expect(flow()?.classList.contains('backup')).toBe(true)
  for (const text of ['3 / 9', '2 / 5', '4 / 4', 'Qualified', '1.3 s'])
    expect(screen.getAllByText(text).length).toBeGreaterThan(0)
  const stream = streams[0]
  const degraded = {
    ...sample,
    state: 'degraded',
    http: { status: 'timeout' },
    icmp: { ...sample.icmp, loss_percent: 0 },
  }
  act(() =>
    stream.send({
      ...live,
      round: 8,
      active_route: 'primary',
      wans: { primary: degraded, backup: sample },
    }),
  )
  expect(container.querySelector('.selected.primary')).toBeTruthy()
  expect(flow()).toBeNull()
  expect(screen.getByText('0')).toBeTruthy()
  expect(screen.getAllByText('Degraded').length).toBeGreaterThan(0)
  act(() => stream.send(live))
  expect(flow()).toBeNull()
  act(() => stream.send({ ...live, round: 8, stale: true, active_route: null }))
  act(() => stream.send({ ...live, round: 8 }))
  expect(flow()).toBeNull()
  act(() => stream.send(offlineLab))
  expect(container.querySelector('.selected')).toBeNull()
  act(() => stream.send({ ...live, session: 'B', round: 1, active_route: 'primary' }))
  act(() => stream.send({ ...live, round: 9 }))
  expect(flow()?.classList.contains('primary')).toBe(true)
  expect(streams).toHaveLength(1)
  unmount()
  expect(stream.close).toHaveBeenCalledOnce()
})
test('silent stream expires, reconnect backs off and retired callbacks cannot change state', async () => {
  vi.useFakeTimers()
  api.mockResolvedValueOnce(Response.json(live)).mockRejectedValueOnce(new TypeError())
  const publish = vi.fn()
  const subscription = subscribe(publish)
  await vi.advanceTimersByTimeAsync(0)
  const first = streams[0]
  first.send(live)
  await vi.advanceTimersByTimeAsync(4600)
  expect(first.close).toHaveBeenCalledOnce()
  expect(publish).toHaveBeenLastCalledWith({ connection: 'Reconnecting' })
  await vi.advanceTimersByTimeAsync(2999)
  expect(api).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(streams).toHaveLength(2)
  publish.mockClear()
  first.send(live)
  first.onerror?.()
  expect(publish).not.toHaveBeenCalled()
  streams[1].onerror?.()
  expect(publish).toHaveBeenLastCalledWith({ connection: 'Offline' })
  subscription.stop()
  await vi.runAllTimersAsync()
  expect(api).toHaveBeenCalledTimes(3)
})
test('late initial HTTP response cannot replace newer stream after manual refresh', async () => {
  let resolveRequest!: (response: Response) => void
  const pending = new Promise<Response>((resolve) => {
    resolveRequest = resolve
  })
  api.mockReturnValueOnce(pending)
  const publish = vi.fn()
  const sub = subscribe(publish)
  sub.refresh()
  await waitFor(() => expect(streams.length).toBe(1))
  streams[0].send(live)
  resolveRequest(Response.json(offlineLab))
  await pending
  await new Promise((resolve) => setTimeout(resolve, 0))
  expect(publish.mock.lastCall?.[0].data).toEqual(live)
  expect(streams.length).toBe(1)
  sub.stop()
})

test('SSE error stops motion immediately and replaces only one subscription', async () => {
  api.mockImplementation(async () => Response.json(live))
  const { container } = render(<App />)
  await screen.findByText('Online')
  vi.useFakeTimers()
  act(() => streams[0].onerror?.())
  expect(container.querySelector('.packet')).toBeNull()
  expect(streams[0].close).toHaveBeenCalledOnce()
  await act(() => vi.advanceTimersByTimeAsync(1000))
  expect(streams).toHaveLength(2)
  expect(container.querySelector('.packet')).toBeTruthy()
  act(() => streams[1].send({ storage: 'error', stale: true }))
  expect(container.querySelector('.packet')).toBeNull()
  expect(screen.getByText('Error')).toBeTruthy()
})
