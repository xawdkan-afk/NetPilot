import { RouteNotice, useRouteNotices } from './RouteNotice'
import { afterEach, expect, test, vi } from 'vitest'
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react'
import { continuous, HistoryView, Plot } from './Charts'
import { groupDecisions, RangePicker } from './Events'
import {
  historyRows,
  merge,
  period,
  switches,
  useSeries,
  useEvents,
  type Reading,
  type EventRow,
} from './history'
import type { Status } from './status'

const now = Date.now() - 5000
const at = (i: number) => new Date(now + i * 100).toISOString()
const probe = { status: 'ok', reason: null } as const
function row(seq: number, rtt: number | null = seq, loss = 0): Reading {
  return {
    session: 'A',
    wan: 'primary',
    seq,
    at: at(seq),
    payload: {
      state: 'healthy',
      target: 'test',
      interface: 'fixture',
      completed_at: at(seq),
      reasons: [],
      dns: probe,
      http: probe,
      icmp: { ...probe, mean_rtt_ms: rtt, loss_percent: loss },
    },
  }
}
function snapshot(n: number): Status {
  return {
    session: 'A',
    round: n,
    controller: 'running',
    laboratory: 'connected',
    stale: false,
    observed_at: at(n),
    wans: { primary: row(n).payload, backup: row(n).payload },
    interval_s: 2,
    active_route: 'primary',
    healthy_streak: null,
    unhealthy_streak: null,
    backup_qualified: null,
    hold_remaining_s: null,
    policy: null,
  }
}
const empty = { items: [], next_cursor: null }
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('merge handles overlap, clock reversal, same timestamps, session replacement and distinct WANs', () => {
  const later = { ...row(4), at: at(1) }
  const before = row(3)
  const rows = merge(
    [before, row(2)],
    [later, before, { ...row(2), session: 'B' }, { ...row(2), wan: 'backup' }],
    period(5),
  )
  expect(rows.map((r) => r.seq)).toEqual([4, 2, 2, 2, 3])
  expect(continuous(later, before, 'mean_rtt_ms')).toBe(false)
  expect(continuous(row(1), { ...row(2), session: 'B' }, 'loss_percent')).toBe(false)
})
test('null latency, skipped rounds and reduced segments break lines without dropping measured loss', () => {
  const outage = row(2, null, 100)
  expect(continuous(row(1), outage, 'mean_rtt_ms')).toBe(false)
  expect(continuous(outage, row(3), 'loss_percent')).toBe(true)
  expect(continuous(row(1), row(3), 'loss_percent')).toBe(false)
  const a = { ...row(1), mean_rtt_ms_segment: 1 }
  expect(continuous(a, { ...row(8), mean_rtt_ms_segment: 1 }, 'mean_rtt_ms')).toBe(true)
  expect(continuous(a, { ...row(8), mean_rtt_ms_segment: 2 }, 'mean_rtt_ms')).toBe(false)
})
test('raw pages reuse the same time bounds, dense ranges request a bounded projection', async () => {
  const get = vi.fn()
  for (const body of [
    { wans: {} },
    { items: [row(2)], next_cursor: 42 },
    { items: [row(1)], next_cursor: null },
    { wans: { primary: { samples: 1201 } } },
    empty,
  ])
    get.mockResolvedValueOnce(Response.json(body))
  vi.stubGlobal('fetch', get)
  const p = period(60),
    signal = new AbortController().signal
  expect((await historyRows(p, signal)).rows.length).toBe(2)
  expect(get.mock.calls[2][0]).toBe(get.mock.calls[1][0] + '&cursor=42')
  expect((await historyRows(p, signal)).dense).toBe(true)
  expect(get.mock.calls[4][0]).toContain('bins=180')
})
test('SSE updates survive delayed history, duplicate rounds and reconnect', async () => {
  let release!: (r: Response) => void
  const pending = new Promise<Response>((resolve) => {
    release = resolve
  })
  const get = vi.fn(async (url: string) =>
    url.includes('reports') ? Response.json({ wans: {} }) : pending,
  )
  vi.stubGlobal('fetch', get)
  const hook = renderHook(({ data }: { data?: Status }) => useSeries(data, 5), {
    initialProps: { data: snapshot(1) as Status | undefined },
  })
  hook.rerender({ data: snapshot(2) })
  await act(async () => release(Response.json({ items: [row(1)], next_cursor: null })))
  await waitFor(() => expect(hook.result.current.history?.rows).toHaveLength(4))
  hook.rerender({ data: snapshot(2) })
  expect(hook.result.current.history?.rows).toHaveLength(4)
  expect(get).toHaveBeenCalledTimes(2)
  hook.rerender({ data: undefined })
  get
    .mockResolvedValueOnce(Response.json({ wans: {} }))
    .mockResolvedValueOnce(Response.json({ items: [row(1), row(2)], next_cursor: null }))
  hook.rerender({ data: snapshot(3) })
  await waitFor(() =>
    expect(hook.result.current.history?.rows.map((r) => r.seq)).toEqual([1, 2, 3, 3]),
  )
})
test('only confirmed switch events become markers at their own times', () => {
  const e = {
    id: 1,
    seq: 2,
    session: 'A',
    at: at(2),
    kind: 'failover',
    payload: { outcome: 'verified' },
  } as EventRow
  expect(
    switches([
      e,
      { ...e, kind: 'operator_requested' },
      { ...e, payload: { outcome: 'failed' } },
      { ...e, kind: 'failback', payload: { outcome: 'reconciled' } },
    ]).map((r) => r.kind),
  ).toEqual(['failover', 'failback'])
})
test('history distinguishes loading, empty stale, and unavailable on retry', async () => {
  const get = vi.fn(async (url: string) =>
    Response.json(url.includes('reports') ? { wans: {} } : empty),
  )
  vi.stubGlobal('fetch', get)
  const data = { ...snapshot(1), stale: true }
  render(<HistoryView data={data} overview={false} table={null} />)
  expect(screen.getByText(/Loading measurements/)).toBeTruthy()
  await screen.findByText('No measurements in this range.')
  expect(screen.getByText(/Historical data only/)).toBeTruthy()
  get.mockRejectedValueOnce(Error('test'))
  fireEvent.change(screen.getByLabelText('Time range'), { target: { value: '60' } })
  await screen.findByText(/Measurements unavailable/)
  fireEvent.click(screen.getByText('Retry'))
  await screen.findByText('No measurements in this range.')
})
test('custom dates are bounded before requests', () => {
  const change = vi.fn()
  render(<RangePicker range={5} change={change} />)
  fireEvent.change(screen.getByLabelText('Time range'), { target: { value: 'custom' } })
  fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-01-01T00:00' } })
  fireEvent.change(screen.getByLabelText('Until'), { target: { value: '2026-03-01T00:00' } })
  fireEvent.click(screen.getByText('Apply'))
  expect(change).not.toHaveBeenCalled()
  expect(screen.getByRole('alert')).toBeTruthy()
})

test('an SSE switch ahead of the browser clock appears immediately and stays on the next round', async () => {
  const at = new Date(Date.now() + 1000).toISOString()
  const event = {
    id: 42,
    session: 'A',
    seq: 2,
    at,
    kind: 'failover',
    payload: { previous_route: 'primary', new_route: 'backup', outcome: 'verified' },
  }
  const get = vi.fn(async (url: string) => {
    const end = new URL(url, 'http://localhost').searchParams.get('end')!
    return Response.json(
      url.includes('reports')
        ? { wans: {} }
        : { ...empty, items: url.includes('events') && end > at ? [event] : [] },
    )
  })
  vi.stubGlobal('fetch', get)
  const view = (n: number) => (
    <HistoryView
      overview
      table={null}
      data={{
        ...snapshot(n),
        latest_event_id: n === 1 ? 41 : 42,
        observed_at: n === 1 ? nowAsString : at,
      }}
    />
  )
  const nowAsString = new Date(now).toISOString()
  const { rerender, container } = render(view(1))
  await screen.findByText(/No matching events/)
  rerender(view(2))
  await waitFor(() => expect(container.querySelectorAll('[data-kind=failover]')).toHaveLength(1))
  expect(container.querySelectorAll('[data-marker=failover]')).toHaveLength(1)
  rerender(view(3))
  expect(container.querySelectorAll('[data-kind=failover]')).toHaveLength(1)
  expect(get.mock.calls.filter(([url]) => url.includes('/events'))).toHaveLength(2)
})

function change(id: number): EventRow {
  return {
    id,
    session: 'A',
    seq: id,
    at: at(id),
    kind: 'failover',
    payload: {
      previous_route: 'primary',
      new_route: 'backup',
      outcome: 'verified',
      reason: 'active_unhealthy',
    },
  }
}

test('only uninterrupted runs of the same decision collapse, leaving raw records in order', () => {
  const held = (n: number): EventRow => ({
    ...change(n),
    kind: 'decision',
    payload: {
      reason: 'neither_path_healthy',
      outcome: 'held',
      states: { primary: 'down', backup: 'down' },
      hold_remaining_s: 12 - n,
    },
  })
  const rows = [held(6), held(5), held(4), change(3), held(2), held(1)]
  const groups = groupDecisions(rows)
  expect(groups.map((g) => g.length)).toEqual([3, 1, 2])
  expect(groups.flat()).toEqual(rows)
  const p = held(1).payload
  for (const delta of [
    { seq: 0 },
    { id: 0 },
    { session: 'B' },
    { at: at(3) },
    { kind: 'health' },
    { payload: { ...p, reason: 'unknown_health' } },
    { payload: { ...p, states: { primary: 'degraded', backup: 'down' } } },
    { payload: { ...p, outcome: 'failed' } },
    { payload: { ...p, new_route: 'backup' } },
  ]) {
    expect(groupDecisions([held(2), { ...held(1), ...delta }])).toHaveLength(2)
  }
})

test('the latest page remains available if the supplemental marker lookup fails', async () => {
  const get = vi.fn(async (url: string) => {
    if (url.includes('kind=')) throw Error('markers')
    return Response.json({ items: [change(8)], next_cursor: 7 })
  })
  vi.stubGlobal('fetch', get)
  const hook = renderHook(() => useEvents(snapshot(8), 1440))
  await waitFor(() => expect(hook.result.current.page?.markerError).toBe(true))
  expect(hook.result.current.page?.items).toEqual([change(8)])
  expect(hook.result.current.error).toBe(false)
})

test('away from Overview only a route change triggers a switch lookup', async () => {
  const get = vi.fn(async () => Response.json({ ...empty, items: [change(3)] }))
  vi.stubGlobal('fetch', get)
  const hook = renderHook((s: Status) => useEvents(s, 1440, '', 20, undefined, true), {
    initialProps: snapshot(1),
  })
  hook.rerender({ ...snapshot(2), latest_event_id: 2 })
  expect(get).not.toHaveBeenCalled()
  hook.rerender({ ...snapshot(3), active_route: 'backup', latest_event_id: 3 })
  await waitFor(() => expect(hook.result.current.page?.items).toEqual([change(3)]))
  hook.rerender({ ...snapshot(4), active_route: 'backup', latest_event_id: 4 })
  expect(get).toHaveBeenCalledTimes(1)
})

test('only newly confirmed switches notify, with dismissal, expiry and no history replay', () => {
  vi.useFakeTimers()
  function View({ s, items }: { s?: Status; items: EventRow[] }) {
    return <RouteNotice {...useRouteNotices(s, items)} />
  }
  const snapshotAt = (n: number) => ({ ...snapshot(n), latest_event_id: n })
  const { rerender } = render(<View s={snapshotAt(1)} items={[change(1)]} />)
  const status = screen.getByRole('status')
  expect(status.textContent).toBe('')
  const rows = [
    {
      ...change(4),
      kind: 'failback',
      payload: { outcome: 'reconciled', previous_route: 'backup', new_route: 'primary' },
    },
    change(3),
    { ...change(2), payload: { outcome: 'failed' } },
    change(1),
  ]
  rerender(<View s={snapshotAt(4)} items={rows} />)
  expect(status.textContent).toMatch(/Failover confirmedprimary → backupThe active WAN/)
  expect(status.querySelector('time')?.dateTime).toBe(at(3))
  fireEvent.click(screen.getByLabelText('Dismiss route notification'))
  expect(status.textContent).toMatch(/Failback confirmedbackup → primary/)
  rerender(<View s={snapshotAt(4)} items={[...rows]} />)
  act(() => vi.advanceTimersByTime(10000))
  expect(status.textContent).toBe('')
  rerender(<View items={rows} />)
  rerender(<View s={snapshotAt(5)} items={[change(5)]} />)
  rerender(<View s={{ ...snapshotAt(6), stale: true }} items={[change(6)]} />)
  rerender(<View s={snapshotAt(7)} items={[change(7)]} />)
  rerender(<View s={{ ...snapshotAt(8), session: 'B' }} items={[{ ...change(8), session: 'B' }]} />)
  expect(status.textContent).toBe('')
  vi.useRealTimers()
})

test('clustered labels keep each exact marker, a keyboard-readable timeline and missing samples', () => {
  const inspect = vi.fn()
  const { container } = render(
    <Plot
      rows={[row(1), row(30, null)]}
      field="mean_rtt_ms"
      inspect={inspect}
      compact
      events={[change(30), change(4), change(3), change(2)]}
    />,
  )
  const plot = screen.getByRole('group')
  expect(plot.getAttribute('aria-description')).toContain('failover')
  const lines = Array.from(container.querySelectorAll('[data-marker] line'), (e) =>
    Number(e.getAttribute('x1')),
  )
  expect(lines).toHaveLength(4)
  expect(new Set(lines).size).toBe(4)
  expect(lines[1] - lines[2]).toBeCloseTo(lines[2] - lines[3])
  expect(container.querySelectorAll('.marker-label')).toHaveLength(2)
  expect(container.querySelector('.marker-label')?.textContent).toContain('3 switches')
  expect(plot.getAttribute('data-missing')).toBe('1')
  fireEvent.keyDown(plot, { key: 'ArrowLeft' })
  expect(inspect).toHaveBeenCalledWith(row(30, null))
})
