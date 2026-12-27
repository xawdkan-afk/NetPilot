import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { paths, type Sample, type Status, type Wan } from './status'

export type Range = number | { start: number; end: number }
export type Period = Exclude<Range, number>
export type Reading = {
  session: string
  seq: number
  wan: Wan
  at: string
  payload: Sample
  mean_rtt_ms_segment?: number
  loss_percent_segment?: number
  health_segment?: number
}
export type EventRow = {
  id: number
  session: string | null
  seq: number | null
  at: string
  kind: string
  payload: Record<string, unknown>
}
export type Page<T> = { items: T[]; next_cursor: number | null }
export type Summary = {
  samples: number
  first_at: string
  last_at: string
  healthy: number
  degraded: number
  down: number
  unknown: number
  mean_rtt_ms: number | null
  min_rtt_ms: number | null
  max_rtt_ms: number | null
  mean_loss_percent: number | null
  missing_rtt: number
  missing_loss: number
}
export type Report = {
  wans: Partial<Record<Wan, Summary>>
  event_count: number
  switches: number
  collection_gaps: number
}
export const minutes = [5, 15, 60, 360, 1440]
export const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
const formatter = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
  timeZoneName: 'short',
})
export const stamp = (at: string | number) => formatter.format(new Date(at))
export const period = (range: Range, end = Date.now() + 1): Period =>
  typeof range === 'number' ? { start: end - range * 60000, end } : range
// A Windows browser can lag behind the WSL timestamp in the SSE frame.
// Include that frame in both the end-exclusive request and the local projection.
export function livePeriod(range: Range, data?: Status) {
  const observed = data?.observed_at ? Date.parse(data.observed_at) : 0
  return period(range, Math.max(Date.now(), observed) + 1)
}

export const inRange = (row: { at: string }, p: Period) =>
  Date.parse(row.at) >= p.start && Date.parse(row.at) < p.end

export async function query<T>(
  resource: 'events' | 'measurements' | 'reports',
  p: Period,
  signal: AbortSignal,
  options: Record<string, string | number> = {},
): Promise<T> {
  const params = new URLSearchParams({
    start: new Date(p.start).toISOString(),
    end: new Date(p.end).toISOString(),
  })
  for (const [key, val] of Object.entries(options)) params.set(key, String(val))
  const response = await fetch('/api/' + resource + '?' + params, {
    credentials: 'omit',
    cache: 'no-store',
    signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]),
  })
  if (!response.ok) throw Error('History unavailable')
  const result = await response.json()
  if (resource === 'reports' ? !result.wans : !Array.isArray(result.items))
    throw Error('Invalid history')
  return result
}

export async function historyRows(p: Period, signal: AbortSignal) {
  const report = await query<Report>('reports', p, signal)
  const dense = Object.values(report.wans).reduce((n, w) => n + w.samples, 0) > 1200
  const rows: Reading[] = []
  let cursor: number | null = null
  do {
    const page: Page<Reading> = await query(
      'measurements',
      p,
      signal,
      dense ? { bins: 180 } : { limit: 200, ...(cursor ? { cursor } : {}) },
    )
    rows.push(...page.items)
    cursor = page.next_cursor
    if (cursor && (dense || rows.length > 1400)) throw Error('History changed during read')
  } while (cursor)
  return { report, dense, rows, p }
}

export function merge(rows: Reading[], incoming: Reading[], p: Period) {
  const map = new Map<string, Reading>()
  for (const r of [...rows, ...incoming]) {
    const key = r.session + ':' + r.seq + ':' + r.wan
    if (inRange(r, p) && !map.has(key)) map.set(key, r)
  }
  return [...map.values()]
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.seq - b.seq)
    .slice(-6000)
}

function samples(s: Status) {
  if (!s.session || !s.round || s.stale) return []
  return paths.map((wan) => ({
    wan,
    session: s.session!,
    seq: s.round!,
    at: s.wans[wan]!.completed_at,
    payload: s.wans[wan]!,
  }))
}

type Series = Awaited<ReturnType<typeof historyRows>>
export function useSeries(data: Status | undefined, range: Range) {
  const [history, setHistory] = useState<Series>()
  const [error, setError] = useState(false)
  const [version, reload] = useState(0)
  const bounds = useEffectEvent(() => livePeriod(range, data))
  const previous = useRef<Status | undefined>(undefined)
  const buffer = useRef<Reading[]>([])
  const online = !!data
  const rolling = typeof range === 'number'
  const session = rolling ? data?.session : null
  useEffect(() => {
    if (!online) return
    const controller = new AbortController()
    const p = bounds()
    buffer.current = []
    setError(false)
    setHistory(undefined)
    historyRows(p, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return
        setHistory({ ...result, rows: merge(result.rows, buffer.current, bounds()) })
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(true)
      })
    return () => controller.abort()
  }, [online, range, session, version])
  useEffect(() => {
    const last = previous.current
    previous.current = data
    if (!rolling || !data) return
    const added = samples(data)
    if (
      last?.session === data.session &&
      last?.round &&
      data.round &&
      (data.round > last.round + 1 ||
        (data.observed_at &&
          last.observed_at &&
          Date.parse(data.observed_at) < Date.parse(last.observed_at)))
    ) {
      reload((n) => n + 1)
      return
    }
    const p = livePeriod(range, data)
    buffer.current = merge(buffer.current, added, p)
    if (buffer.current.length >= 1200) {
      reload((n) => n + 1)
      return
    }
    setHistory((h) => (h ? { ...h, rows: merge(h.rows, added, p) } : h))
  }, [data, range, rolling])
  return { history, error, retry: () => reload((n) => n + 1) }
}

export const switches = (events: EventRow[]) =>
  events.filter(
    (e) =>
      ['failover', 'failback'].includes(e.kind) &&
      ['verified', 'reconciled'].includes(String(e.payload.outcome)),
  )

export type EventPage = {
  items: EventRow[]
  next_cursor: number | null
  p: Period
  limited?: boolean
  markerError?: boolean
}
export function useEvents(
  data: Status | undefined,
  range: Range,
  kind = '',
  limit = 200,
  older?: { cursor: number; p: Period },
  routeOnly = false,
) {
  const [page, setPage] = useState<EventPage>()
  const [error, setError] = useState(false)
  const [version, reload] = useState(0)
  const online = !!data
  const current = !older && typeof range === 'number'
  const bounds = useEffectEvent(() => livePeriod(range, data))
  const watermark = current && !routeOnly ? data?.latest_event_id : null
  const route = routeOnly ? data?.active_route : null
  const lastRoute = useRef<typeof route>(null)
  const session = current ? data?.session : null
  useEffect(() => {
    setPage(undefined)
  }, [range, kind, older, limit])
  useEffect(() => {
    // Off Overview, only look up event evidence for an actual route change.
    const previous = lastRoute.current
    lastRoute.current = route
    if (!online || (routeOnly && (!previous || !route || previous === route))) return
    const controller = new AbortController()
    const signal = controller.signal
    const p = older?.p ?? bounds()
    setError(false)
    async function read() {
      const result = await query<Page<EventRow>>('events', p, signal, {
        limit,
        ...(kind ? { kind } : {}),
        ...(older ? { cursor: older.cursor } : {}),
      })
      let limited = false
      if (!routeOnly && limit === 200 && result.next_cursor) {
        // A busy action/health feed must not hide older switch markers.
        // Serve the newest page independently of slower supplementary markers.
        if (signal.aborted) return
        setPage({ ...result, p })
        const groups = await Promise.all(
          ['failover', 'failback'].map((kind) =>
            query<Page<EventRow>>('events', p, signal, { limit, kind }),
          ),
        ).catch(() => null)
        if (!groups) {
          if (!signal.aborted) setPage({ ...result, p, markerError: true })
          return
        }
        limited = groups.some((g) => g.next_cursor !== null)
        result.items = [
          ...new Map(
            [...result.items, ...groups.flatMap((g) => g.items)].map((e) => [e.id, e]),
          ).values(),
        ].sort((a, b) => b.id - a.id)
      }
      if (!signal.aborted) setPage({ ...result, p, limited })
    }
    read().catch(() => {
      if (!signal.aborted) setError(true)
    })
    return () => controller.abort()
  }, [online, watermark, session, range, kind, limit, older, version, routeOnly, route])
  const window = livePeriod(range, data)
  const visible =
    current && page ? { ...page, items: page.items.filter((item) => inRange(item, window)) } : page
  return { page: visible, online, error, retry: () => reload((n) => n + 1) }
}
