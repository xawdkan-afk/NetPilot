import {
  historyRows,
  query,
  switches,
  type Reading,
  type EventRow,
  type Page,
  type Period,
} from './history'

export function words(s: unknown) {
  return String(s ?? 'unknown')
    .replaceAll('_', ' ')
    .replaceAll('-', ' ')
}
function fields(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}
export function decision(e: EventRow) {
  const p = e.payload
  const d = e.kind === 'operator_result' ? fields(p.detail) : p
  const states = fields(d.states)
  const streak = fields(d.healthy_streak)
  return {
    d,
    states,
    streak,
    reason: d.reason ?? (typeof p.detail === 'string' ? p.detail : undefined),
  }
}
export function eventFacts(e: EventRow) {
  const p = e.payload
  const { d, states, streak, reason } = decision(e)
  const profile = fields(p.profile)
  const reasons: Record<string, string> = {
    active_unhealthy: 'The active WAN met the failure threshold and the alternate qualified.',
    primary_recovered: 'Primary recovery qualified for automatic return.',
    requested_failback: 'The operator requested a qualified return to primary.',
    request_ineligible:
      'The controller declined the request because eligibility conditions were unmet.',
    unknown_health: 'WAN health was unknown. The controller retained the route.',
    neither_path_healthy: 'Neither WAN was healthy enough to take over.',
    kernel_readback: 'The controller read the selected route from Linux.',
  }
  const facts: [string, string][] = []
  function add(label: string, value: unknown) {
    if (typeof value === 'number' || typeof value === 'string') facts.push([label, String(value)])
  }
  add('Round', e.seq ?? d.round)
  if (p.kind) add('Action', words(p.kind))
  if (profile.wan)
    add(
      'Requested profile',
      words(profile.wan) + ' · ' + profile.delay_ms + ' ms · ' + profile.loss_percent + '% loss',
    )
  if (d.previous_route || d.new_route)
    add('Route', (d.previous_route ? words(d.previous_route) + ' → ' : '') + words(d.new_route))
  if (reason) add('Reason', reasons[String(reason)] ?? words(reason))
  if (Array.isArray(p.reasons) && p.reasons.length)
    add('Probe findings', p.reasons.map((r) => words(r).replace('.', ' · ')).join(', '))
  if (states.primary || states.backup)
    add('WAN health', 'Primary ' + words(states.primary) + ' · Backup ' + words(states.backup))
  if (d.outcome && (e.kind !== 'operator_result' || d.outcome !== p.outcome))
    add('Controller decision', words(d.outcome))
  if (e.kind === 'operator_result') {
    add('Operator result', words(p.outcome))
    const profiles = fields(fields(d.simulation).profiles)
    for (const wan of ['primary', 'backup']) {
      const profile = fields(profiles[wan])
      if (profile.delay_ms != null && profile.loss_percent != null)
        add(
          wan === 'primary' ? 'Primary profile' : 'Backup profile',
          profile.delay_ms + ' ms · ' + profile.loss_percent + '% loss',
        )
    }
  }
  if (streak.primary != null) add('Primary health', streak.primary + ' consecutive healthy rounds')
  if (typeof d.hold_remaining_s === 'number')
    add('Hold-down remaining', Number(d.hold_remaining_s.toFixed(2)) + ' s')
  if (p.revision) add('Policy revision', String(p.revision).slice(0, 8))
  if (p.id) add('Action ID', p.id)
  return facts
}

// Raw pages always use the original, end-exclusive UTC bounds. Never consume chart bins.
async function* pages<T>(
  resource: 'measurements' | 'events',
  p: Period,
  signal: AbortSignal,
  kind = '',
) {
  let cursor: number | null = null
  do {
    const page: Page<T> = await query(resource, p, signal, {
      limit: 200,
      ...(cursor ? { cursor } : {}),
      ...(kind ? { kind } : {}),
    })
    const next: number | null = page.next_cursor
    if (
      next !== null &&
      (!Number.isSafeInteger(next) ||
        next <= 0 ||
        (cursor !== null && next >= cursor) ||
        !page.items.length)
    )
      throw Error('Invalid cursor')
    yield page.items
    cursor = next
  } while (cursor !== null)
}

export async function loadReport(p: Period, signal: AbortSignal) {
  const history = await historyRows(p, signal)
  const counts = {
    events: 0,
    failover: 0,
    failback: 0,
    down: 0,
    recovered: 0,
    missing: 0,
    requests: 0,
  }
  const outcomes = new Map<string, number>()
  const markers: EventRow[] = [],
    highlights: EventRow[] = []
  for await (const rows of pages<EventRow>('events', p, signal)) {
    counts.events += rows.length
    for (const e of rows) {
      const v = e.payload
      const route = switches([e]).length > 0
      const down = e.kind === 'health' && v.to === 'down'
      const recovery =
        e.kind === 'health' && v.to === 'healthy' && ['down', 'degraded'].includes(String(v.from))
      if (route) {
        if (e.kind === 'failover') counts.failover++
        else counts.failback++
        if (markers.length < 200) markers.push(e)
      }
      if (down) counts.down++
      if (recovery) counts.recovered++
      if ((route || down || recovery) && highlights.length < 8) highlights.push(e)
      if (e.kind === 'collection_gap' && typeof v.missing_frames === 'number')
        counts.missing += v.missing_frames
      if (e.kind === 'operator_requested') counts.requests++
      if (e.kind === 'operator_result') {
        const name = words(v.outcome)
        outcomes.set(name, (outcomes.get(name) ?? 0) + 1)
      }
    }
  }
  const total = Object.values(history.report.wans).reduce((n, w) => n + w.samples, 0)
  if (
    counts.events !== history.report.event_count ||
    (!history.dense && history.rows.length !== total)
  )
    throw Error('History changed')
  history.rows.sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.seq - b.seq)
  return { ...history, counts, markers, highlights, total, outcomes, generated: Date.now() }
}

export function csvLine(values: unknown[]) {
  return (
    values
      .map((v) => {
        let s = String(v ?? '')
        if (typeof v === 'string' && /^(?:[\t\r\n]|[\s\p{Cc}\p{Cf}]*[=+@\-＝＋－＠])/u.test(s))
          s = "'" + s
        return '"' + s.replaceAll('"', '""') + '"'
      })
      .join(',') + '\r\n'
  )
}
const headings = {
  measurements: [
    'id',
    'observed_utc',
    'session',
    'round',
    'wan',
    'health',
    'mean_rtt_ms',
    'loss_percent',
    'icmp_sent',
    'icmp_received',
    'icmp_status',
    'dns_status',
    'http_status',
    'reasons',
  ],
  events: [
    'id',
    'recorded_utc',
    'session',
    'round',
    'type',
    'wan',
    'from_health',
    'to_health',
    'previous_route',
    'new_route',
    'primary_health',
    'backup_health',
    'reason',
    'outcome',
    'action',
    'action_id',
    'delay_ms',
    'loss_percent',
    'primary_healthy_rounds',
    'missing_frames',
  ],
}
function values(r: EventRow | (Reading & { id: number })) {
  const common = [r.id, new Date(r.at).toISOString(), r.session, r.seq]
  if ('wan' in r) {
    const w = r.payload
    return [
      ...common,
      r.wan,
      w.state,
      w.icmp.mean_rtt_ms,
      w.icmp.loss_percent,
      w.icmp.sent,
      w.icmp.received,
      w.icmp.status,
      w.dns.status,
      w.http.status,
      w.reasons.join(' | '),
    ]
  }
  const v = r.payload
  const { d, states, reason, streak } = decision(r)
  const f = fields(v.profile)
  return [
    ...common,
    r.kind,
    v.wan ?? f.wan,
    v.from,
    v.to,
    d.previous_route,
    d.new_route,
    states.primary,
    states.backup,
    reason ?? (Array.isArray(v.reasons) ? v.reasons.join(' | ') : null),
    v.outcome,
    v.kind,
    v.id,
    f.delay_ms,
    f.loss_percent,
    streak.primary,
    v.missing_frames,
  ]
}
export async function csvExport(
  resource: keyof typeof headings,
  p: Period,
  signal: AbortSignal,
  kind = '',
  expected?: number,
) {
  const parts: BlobPart[] = ['\uFEFF', csvLine(headings[resource])]
  let count = 0
  for await (const rows of pages<Parameters<typeof values>[0]>(resource, p, signal, kind)) {
    count += rows.length
    parts.push(new Blob([rows.map((r) => csvLine(values(r))).join('')]))
  }
  if (expected != null && count !== expected) throw Error('History changed')
  return new Blob(parts, { type: 'text/csv;charset=utf-8' })
}
