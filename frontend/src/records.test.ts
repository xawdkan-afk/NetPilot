import { afterEach, test, expect, vi } from 'vitest'
import { csvLine, csvExport, loadReport, eventFacts } from './records'
import type { EventRow } from './history'

afterEach(() => vi.unstubAllGlobals())
const p = {
  start: Date.parse('2026-05-05T05:00:00+05:00'),
  end: Date.parse('2026-05-05T06:00:00+05:00'),
}
const event: EventRow = {
  kind: 'failback',
  payload: {
    reason: 'requested_failback',
    previous_route: 'backup',
    new_route: 'primary',
    outcome: 'verified',
    healthy_streak: { primary: 7 },
  },
  id: 8,
  session: 'example',
  seq: 33,
  at: new Date(p.start).toISOString(),
}

test('CSV preserves nulls, zeros and quoted text while neutralizing spreadsheet formulas', () => {
  expect(csvLine([null, 0, 'a,"b"\nc', '=x', '  +x', '-2', '@cmd', '\t1', '\uFEFF=x'])).toBe(
    `"","0","a,""b""\nc","'=x","'  +x","'-2","'@cmd","'\t1","'\uFEFF=x"\r\n`,
  )
})
test('filtered raw export keeps the same bounds through every page, aborts on cursor loops and changed totals', async () => {
  const fetcher = vi.fn(async (url: string) => {
    const u = new URL(url, 'http://localhost')
    expect(u.searchParams.get('start')).toBe('2026-05-05T00:00:00.000Z')
    expect(u.searchParams.get('kind')).toBe('failback')
    expect(u.searchParams.has('bins')).toBe(false)
    const cursor = u.searchParams.get('cursor')
    return Response.json({
      items: [{ ...event, id: cursor ? 6 : 8 }],
      next_cursor: cursor ? null : 8,
    })
  })
  vi.stubGlobal('fetch', fetcher)
  const run = (expected: number) =>
    csvExport('events', p, new AbortController().signal, 'failback', expected)
  expect((await run(2)).size).toBeGreaterThan(300)
  expect(fetcher).toHaveBeenCalledTimes(2)
  await expect(run(3)).rejects.toThrow(/changed/)
  vi.stubGlobal('fetch', () => Response.json({ items: [event], next_cursor: 5 }))
  await expect(run(2)).rejects.toThrow(/cursor/)
})
test('statistics come from persisted totals even when the projection has one row, and all event pages count', async () => {
  vi.stubGlobal('fetch', (url: string) => {
    if (url.includes('reports'))
      return Response.json({
        wans: { primary: { samples: 9000, mean_rtt_ms: 10, down: 4 } },
        event_count: 6,
      })
    if (url.includes('measurements'))
      return Response.json({
        items: [{ wan: 'primary', at: event.at, payload: { icmp: { mean_rtt_ms: 600 } } }],
        next_cursor: null,
      })
    if (!url.includes('cursor'))
      return Response.json({
        items: [event, { kind: 'failover', payload: { outcome: 'failed' } }],
        next_cursor: 7,
      })
    return Response.json({
      items: [
        { kind: 'health', payload: { to: 'down' } },
        { kind: 'health', payload: { from: 'down', to: 'healthy' } },
        { kind: 'operator_result', payload: { outcome: 'rejected' } },
        { kind: 'collection_gap', payload: { missing_frames: 3 } },
      ],
      next_cursor: null,
    })
  })
  const r = await loadReport(p, new AbortController().signal)
  expect(r.report.wans.primary?.mean_rtt_ms).toBe(10)
  expect(r.rows).toHaveLength(1)
  expect(r.total).toBe(9000)
  expect(r.counts).toMatchObject({ failover: 0, failback: 1, down: 1, recovered: 1, missing: 3 })
  expect(r.outcomes.get('rejected')).toBe(1)
  expect(eventFacts(event)).toContainEqual(['Primary health', '7 consecutive healthy rounds'])
})

test('measurement CSV uses all raw pages for a dense range and refuses partial downloads', async () => {
  const fetcher = vi.fn(async (url: string) => {
    const u = new URL(url, 'http://localhost')
    const cursor = Number(u.searchParams.get('cursor') ?? 1202)
    expect(u.searchParams.has('bins')).toBe(false)
    expect(u.searchParams.get('limit')).toBe('200')
    const items = Array.from({ length: Math.min(200, cursor - 1) }, (_, i) => ({
      id: cursor - i - 1,
      at: event.at,
      wan: 'primary',
      seq: cursor - i - 1,
      session: 'fixture',
      payload: {
        state: 'down',
        reasons: [],
        icmp: { status: 'timeout', mean_rtt_ms: null, loss_percent: 100 },
        dns: {},
        http: {},
      },
    }))
    return Response.json({ items, next_cursor: cursor > 201 ? cursor - 200 : null })
  })
  vi.stubGlobal('fetch', fetcher)
  const blob = await csvExport('measurements', p, new AbortController().signal, '', 1201)
  expect(fetcher).toHaveBeenCalledTimes(7)
  const reader = new FileReader()
  const output = new Promise<string>(
    (resolve) => (reader.onload = () => resolve(String(reader.result))),
  )
  reader.readAsText(blob)
  const rows = (await output).trim().split('\r\n')
  expect(rows).toHaveLength(1202)
  expect(rows[1]).toMatch(/^"1201".*"down","","100"/)
  expect(rows.at(-1)).toMatch(/^"1"/)
})
