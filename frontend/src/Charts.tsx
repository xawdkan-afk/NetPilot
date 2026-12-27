import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChartNoAxesCombined } from 'lucide-react'
import {
  inRange,
  livePeriod,
  stamp,
  switches,
  useEvents,
  useSeries,
  zone,
  type Reading,
  type Range,
  type EventRow,
} from './history'
import { paths, type Status, type Wan } from './status'
import { Indicator, Metric, PanelTitle, Protocols } from './ui'
import { Events, RangePicker } from './Events'

type Field = 'mean_rtt_ms' | 'loss_percent'
const latency = 'mean_rtt_ms',
  loss = 'loss_percent'
const key = (row: Reading) => row.session + ':' + row.seq
function value(row: Reading, field: Field) {
  const v = row.payload.icmp[field]
  return v == null || !Number.isFinite(v) || v < 0 || (field === loss && v > 100) ? null : v
}
export function continuous(a: Reading, b: Reading, field: Field) {
  const segment = `${field}_segment` as const
  return (
    a.session === b.session &&
    a.wan === b.wan &&
    b.seq > a.seq &&
    (b.seq === a.seq + 1 || (a[segment] != null && b[segment] === a[segment])) &&
    value(a, field) != null &&
    value(b, field) != null
  )
}
export function Legend() {
  return (
    <div className="legend5">
      {paths.map((w) => (
        <span key={w}>
          <i className={'key ' + w} />
          {w === 'primary' ? 'Primary' : 'Backup'}
        </span>
      ))}
    </div>
  )
}
function pair(rows: Reading[], selected: Reading) {
  return rows.filter((r) => key(r) === key(selected))
}
function Inspect({ rows, selected }: { rows: Reading[]; selected: Reading }) {
  return (
    <div className="inspect">
      <div>
        <strong>Round {selected.seq}</strong> · {stamp(selected.at)}
      </div>
      {pair(rows, selected).map((r) => (
        <div key={r.wan} className="reading">
          <b className={r.wan}>{r.wan}</b>
          <Indicator value={r.payload.state} />
          <Metric value={value(r, latency)} unit="ms" />
          <Metric value={value(r, loss)} unit="%" />
          <Protocols sample={r.payload} />
          {r.payload.reasons.length > 0 && <span>{r.payload.reasons.join(' · ')}</span>}
        </div>
      ))}
    </div>
  )
}

function axisTime(ms: number, long: boolean) {
  return new Date(ms).toLocaleString(undefined, {
    ...(long ? ({ month: 'short', day: 'numeric' } as const) : {}),
    hour: '2-digit',
    minute: '2-digit',
    second: long ? undefined : '2-digit',
    hourCycle: 'h23',
  })
}
function niceMax(max: number) {
  if (max === 0) return 1
  const unit = 10 ** Math.floor(Math.log10(max))
  return (Math.ceil((max / unit) * 2) * unit) / 2
}
const healthColor = {
  healthy: 'var(--ok)',
  degraded: 'var(--warn)',
  down: 'var(--bad)',
  unknown: 'var(--wire)',
}
export function Plot({
  rows,
  events,
  field,
  inspect,
  compact,
  printing = false,
}: {
  rows: Reading[]
  events: EventRow[]
  field: Field | 'health'
  inspect: (r: Reading) => void
  compact: boolean
  printing?: boolean
}) {
  const host = useRef<HTMLDivElement>(null)
  const [screenWidth, setWidth] = useState(620)
  const width = printing ? 688 : screenWidth
  const [hover, setHover] = useState<Reading>()
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.max(200, Math.floor(entry.contentRect.width))),
    )
    observer.observe(host.current!)
    return () => observer.disconnect()
  }, [])
  const health = field === 'health'
  const left = health ? 70 : 56,
    right = width - 10,
    top = events.some((e) => e.kind === 'failover' || e.kind === 'failback') ? 43 : 18,
    bottom = top + (health ? 62 : printing ? 120 : compact ? 138 : 184)
  const unit = field === latency ? 'ms' : '%'
  const markers = useMemo(() => switches(events), [events])
  const start = Math.min(Date.parse(rows[0].at), ...markers.map((e) => Date.parse(e.at)))
  const end = Math.max(
    start + 1000,
    Date.parse(rows.at(-1)!.at),
    ...markers.map((e) => Date.parse(e.at)),
  )
  const x = useCallback(
    (at: string) => left + ((right - left) * (Date.parse(at) - start)) / (end - start),
    [left, right, start, end],
  )
  const max = field === loss ? 100 : niceMax(Math.max(...rows.map((r) => value(r, latency) ?? 0)))
  const y = useCallback((v: number) => bottom - (v / max) * (bottom - top), [bottom, max, top])
  const long = end - start >= 3600000
  const ticks = Math.max(
    1,
    Math.min(
      Math.floor((end - start) / 1000),
      Math.min(6, Math.floor((right - left) / (long ? 150 : 98))),
    ),
  )
  const lines = useMemo(
    () =>
      paths.map((wan, index) => {
        const list = rows.filter((r) => r.wan === wan)
        const color = 'var(--' + wan + ')'
        let d = '',
          points = ''
        const bands: Record<string, string> = {}
        list.forEach((r, i) => {
          const prev = list[i - 1]
          const pos = x(r.at)
          if (field === 'health') {
            const state = r.payload.state
            const next = list[i + 1]
            const linked =
              next &&
              next.session === r.session &&
              (next.seq === r.seq + 1 ||
                (r.health_segment != null && next.health_segment === r.health_segment))
            const to = linked ? Math.max(pos + 1, x(next.at)) : pos + 2
            bands[state] = (bands[state] ?? '') + `M${pos} ${top + 14 + index * 32}H${to}`
            return
          }
          const v = value(r, field)
          if (v == null) return
          const coord = pos + ' ' + y(v)
          d += (prev && continuous(prev, r, field) ? 'L' : 'M') + coord
          points += 'M' + coord + 'h0.01'
        })
        return health ? (
          <g key={wan}>
            <text x="0" y={top + 18 + index * 32}>
              {wan === 'primary' ? 'Primary' : 'Backup'}
            </text>
            {Object.entries(bands).map(([state, d]) => (
              <path
                key={state}
                d={d}
                stroke={healthColor[state as keyof typeof healthColor]}
                strokeWidth="16"
              />
            ))}
          </g>
        ) : (
          <g key={wan} stroke={color} fill="none" strokeLinecap="round">
            <path d={d} strokeWidth={index ? 2 : 3.5} strokeDasharray={index ? '6 6' : undefined} />
            <path
              d={points}
              strokeWidth={index ? (list.length > 150 ? 1.4 : 3) : list.length > 150 ? 3.5 : 5}
            />
          </g>
        )
      }),
    [rows, field, health, x, y, top],
  )
  function point(clientX: number) {
    const px = clientX - host.current!.getBoundingClientRect().left
    return rows.reduce((best, r) => (Math.abs(x(r.at) - px) < Math.abs(x(best.at) - px) ? r : best))
  }
  // Reserve space for the widest count, including at the edges. Only labels
  // share space. Each switch still has its own line, timestamp and title.
  const labels: { center: number; rows: EventRow[] }[] = []
  for (const e of [...markers].sort((a, b) => x(a.at) - x(b.at))) {
    const center = Math.max(50, Math.min(width - 50, x(e.at)))
    const last = labels.at(-1)
    if (last && center - last.center < 100) last.rows.push(e)
    else labels.push({ center, rows: [e] })
  }
  const focus = hover && rows.includes(hover) ? hover : undefined
  return (
    <div
      className="plot"
      data-field={field}
      data-points={rows.length}
      data-peak={health ? undefined : Math.max(-1, ...rows.map((r) => value(r, field) ?? -1))}
      data-missing={health ? undefined : rows.filter((r) => value(r, field) == null).length}
      ref={host}
      tabIndex={0}
      role="group"
      aria-label={`${health ? 'WAN health' : field === loss ? 'Packet loss' : 'Latency'} chart. Arrow keys inspect samples, Enter selects.`}
      aria-description={
        markers.length ? markers.map((e) => e.kind + ' · ' + stamp(e.at)).join('. ') : undefined
      }
      onPointerMove={(e) => setHover(point(e.clientX))}
      onPointerLeave={() => setHover(undefined)}
      onClick={(e) => {
        const r = point(e.clientX)
        setHover(r)
        inspect(r)
      }}
      onBlur={() => setHover(undefined)}
      onKeyDown={(e) => {
        if (e.key === 'Escape') setHover(undefined)
        if (e.key === 'Enter' && focus) inspect(focus)
        if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
          e.preventDefault()
          const i = focus ? rows.indexOf(focus) : rows.length
          const r =
            rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === 'ArrowLeft' ? -1 : 1)))]
          setHover(r)
          inspect(r)
        }
      }}
    >
      <svg
        viewBox={`0 0 ${width} ${bottom + 32}`}
        width="100%"
        height={bottom + 32}
        aria-hidden="true"
      >
        {!health &&
          [0, 1, 2, 3, 4].map((i) => (
            <g key={i}>
              <line
                x1={left}
                x2={right}
                y1={y((i * max) / 4)}
                y2={y((i * max) / 4)}
                stroke="var(--border)"
                strokeDasharray="3 4"
              />
              <text x={left - 7} y={y((i * max) / 4) + 4} textAnchor="end">
                {Number(((i * max) / 4).toPrecision(3))}
              </text>
            </g>
          ))}
        {Array.from({ length: ticks + 1 }, (_, i) => (
          <text
            key={i}
            x={left + ((right - left) * i) / ticks}
            y={bottom + 22}
            textAnchor={i === 0 ? 'start' : i === ticks ? 'end' : 'middle'}
          >
            {axisTime(start + ((end - start) * i) / ticks, long)}
          </text>
        ))}
        {lines}
        {labels.map(({ center, rows }) => (
          <text key={rows[0].id} className="marker-label" x={center} y={20} textAnchor="middle">
            {rows.length > 1
              ? rows.length + ' switches'
              : rows[0].kind === 'failover'
                ? 'Failover'
                : 'Failback'}
            <title>{rows.map((e) => e.kind + ' · ' + stamp(e.at)).join('\n')}</title>
          </text>
        ))}
        {markers.map((e) => (
          <g key={e.id} data-marker={e.kind}>
            <line
              x1={x(e.at)}
              x2={x(e.at)}
              y1={top - 6}
              y2={bottom}
              stroke="var(--warn)"
              strokeDasharray="4 4"
            />
            <path d={`M${x(e.at) - 4} ${top - 9}h8l-4 7z`} fill="var(--warn)">
              <title>
                {e.kind} · {stamp(e.at)}
              </title>
            </path>
          </g>
        ))}
        {focus && (
          <line x1={x(focus.at)} x2={x(focus.at)} y1={top} y2={bottom} stroke="var(--muted)" />
        )}
      </svg>
      {focus && (
        <div
          className="tip"
          role="tooltip"
          style={{ left: Math.max(0, Math.min(width - 224, x(focus.at) - 112)) }}
        >
          {stamp(focus.at)} · #{focus.seq}
          {pair(rows, focus).map((r) => (
            <div key={r.wan}>
              <b className={r.wan}>{r.wan}</b>
              {field === 'health' ? (
                r.payload.state
              ) : (
                <Metric unit={unit} value={value(r, field)} />
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Stats({ rows, wan, mean }: { rows: Reading[]; wan: Wan; mean?: number | null }) {
  const values = rows
    .filter((r) => r.wan === wan)
    .map((r) => value(r, latency))
    .filter((v) => v !== null)
  const average =
    mean === undefined && values.length ? values.reduce((a, b) => a + b, 0) / values.length : mean
  return (
    <div className="stats">
      <b className={wan}>{wan}</b>
      Min <Metric unit="ms" value={values.length ? Math.min(...values) : null} />
      Avg <Metric unit="ms" value={average} />
      Max <Metric unit="ms" value={values.length ? Math.max(...values) : null} />
    </div>
  )
}

export function HistoryView({
  data,
  overview,
  table,
  overviewFeed,
}: {
  data?: Status
  overview: boolean
  overviewFeed?: ReturnType<typeof useEvents>
  table: React.ReactNode
}) {
  const [range, setRange] = useState<Range>(5)
  const [metric, setMetric] = useState<Field>(latency)
  const [selection, select] = useState<Reading>()
  const { history, error, retry } = useSeries(data, range)
  const localFeed = useEvents(overviewFeed ? undefined : data, overview ? 1440 : range)
  const feed = overviewFeed ?? localFeed
  const rows = history?.rows ?? []
  const window = livePeriod(range, data)
  const events = feed.page?.items.filter((e) => inRange(e, window)) ?? []
  const chosen = (selection && rows.find((r) => key(r) === key(selection))) || rows.at(-1)
  const markers = switches(events)
  const plots: (Field | 'health')[] = overview ? [metric] : [latency, loss, 'health']
  const content = (
    <>
      {!overview && (
        <RangePicker
          range={range}
          change={(range) => {
            setRange(range)
            select(undefined)
          }}
        />
      )}
      <div className="history-body">
        {overview && (
          <div className="chart-head">
            <div className="tabs">
              {([latency, loss] as const).map((m) => (
                <button key={m} aria-pressed={metric === m} onClick={() => setMetric(m)}>
                  {m === latency ? 'Latency' : 'Packet loss'}
                </button>
              ))}
            </div>
            <span>Last 5 min</span>
          </div>
        )}
        {error ? (
          <p role="alert">
            Measurements unavailable. <button onClick={retry}>Retry</button>
          </p>
        ) : !history ? (
          <p>{data ? 'Loading measurements…' : 'Waiting for backend'}</p>
        ) : !rows.length ? (
          <p>No measurements in this range.</p>
        ) : (
          <>
            <div className="chart-head">
              <Legend />
              <span>
                {zone} · {history.dense ? 'Sampled' : 'Observed'} span
              </span>
            </div>
            {plots.map((field) => (
              <div key={field} className="trace">
                <h3>
                  {field === latency
                    ? 'Round-trip latency · ms'
                    : field === loss
                      ? 'Packet loss · %'
                      : 'WAN health'}
                </h3>
                {field === 'health' && (
                  <div className="health-key">
                    {Object.keys(healthColor).map((s) => (
                      <Indicator key={s} value={s} />
                    ))}
                  </div>
                )}
                <Plot
                  rows={rows}
                  field={field}
                  events={events}
                  inspect={select}
                  compact={overview}
                />
                {!overview &&
                  field === latency &&
                  paths.map((w) => (
                    <Stats
                      key={w}
                      wan={w}
                      rows={rows}
                      mean={history.dense ? history.report.wans[w]?.mean_rtt_ms : undefined}
                    />
                  ))}
              </div>
            ))}
            {history.dense && (
              <p>
                Extrema and selected readings shown. Full-range averages as of{' '}
                {stamp(history.p.end)}.
              </p>
            )}
            {history.report.collection_gaps > 0 && (
              <p className="stale">{history.report.collection_gaps} collection gaps recorded</p>
            )}
            {markers.length > 0 && (
              <div className="switches">
                {markers.slice(0, overview ? 2 : 8).map((e) => (
                  <span key={e.id}>
                    ▾ {e.kind === 'failover' ? 'Failover' : 'Failback'} · {stamp(e.at)}
                  </span>
                ))}
              </div>
            )}
            {feed.page?.limited && <p>Only the latest 200 markers per type are available.</p>}
            {(feed.page?.markerError || (!overview && feed.error)) && (
              <p role="alert">
                Some route markers unavailable. <button onClick={feed.retry}>Retry</button>
              </p>
            )}
            {!overview && chosen && (
              <>
                <Inspect rows={rows} selected={chosen} />
                {selection && <button onClick={() => select(undefined)}>Follow latest</button>}
              </>
            )}
          </>
        )}
        {(!data || data.stale) && history && (
          <p>Historical data only · live monitoring unavailable</p>
        )}
      </div>
    </>
  )
  return overview ? (
    <>
      <section className="panel performance">
        {table}
        {content}
      </section>
      <Events overview feed={feed} />
    </>
  ) : (
    <>
      <section className="panel performance">{table}</section>
      <section className="panel">
        <div className="panel-head">
          <PanelTitle icon={ChartNoAxesCombined}>Performance history</PanelTitle>
        </div>
        {content}
      </section>
    </>
  )
}
