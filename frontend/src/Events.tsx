import { useState } from 'react'
import {
  ArrowUpRight,
  History,
  ChevronRight,
  ArrowLeftRight,
  Activity,
  Terminal,
  Info,
} from 'lucide-react'
import { minutes, stamp, zone, useEvents, type Range, type Period, type EventRow } from './history'
import type { Status } from './status'
import { CsvButton } from './Export'
import { words, decision, eventFacts } from './records'
import { PanelTitle } from './ui'

export function RangePicker({ range, change }: { range: Range; change: (v: Range) => void }) {
  const [custom, setCustom] = useState(typeof range !== 'number')
  const [invalid, setInvalid] = useState(false)
  return (
    <div className="range">
      <label>
        Time range{' '}
        <select
          value={custom ? 'custom' : String(range)}
          onChange={(e) => {
            const isCustom = e.target.value === 'custom'
            setCustom(isCustom)
            setInvalid(false)
            if (!isCustom) change(Number(e.target.value))
          }}
        >
          {minutes.map((m, i) => (
            <option key={m} value={m}>
              Last {['5 minutes', '15 minutes', 'hour', '6 hours', '24 hours'][i]}
            </option>
          ))}
          <option value="custom">Custom</option>
        </select>
      </label>
      {custom && (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const f = new FormData(e.currentTarget)
            const [start, end] = ['start', 'end'].map((k) => Date.parse(String(f.get(k))))
            const valid = end > start && end - start <= 31 * 86400000
            setInvalid(!valid)
            if (valid) change({ start, end })
          }}
        >
          <label>
            From <input type="datetime-local" required name="start" />
          </label>
          <label>
            Until <input type="datetime-local" required name="end" />
          </label>
          <button>Apply</button>
          {invalid && <span role="alert">Choose an increasing range of at most 31 days.</span>}
        </form>
      )}
      <span>{zone}</span>
    </div>
  )
}

const kinds: Record<string, string> = {
  health: 'Health transition',
  failover: 'Failover',
  failback: 'Failback',
  manual_route: 'Manual route',
  operator_requested: 'Operator request',
  operator_result: 'Operator result',
  routing_error: 'Routing error',
  collection_gap: 'Collection gap',
  configuration_requested: 'Configuration requested',
  configuration_applied: 'Configuration applied',
  decision: 'Routing decision',
  startup: 'Controller started',
}
export function describe({ kind, payload: p }: EventRow) {
  if (kind === 'health') return words(p.wan) + ' WAN · ' + words(p.from) + ' → ' + words(p.to)
  if (['failover', 'failback', 'manual_route'].includes(kind))
    return kinds[kind] + ' · ' + words(p.previous_route) + ' → ' + words(p.new_route)
  if (kind === 'operator_requested') return 'Requested · ' + words(p.kind)
  if (kind === 'operator_result') return 'Operator action · ' + words(p.outcome)
  if (kind === 'collection_gap')
    return 'Collection gap · ' + words(p.missing_frames) + ' missed rounds'
  return (kinds[kind] ?? words(kind)) + (p.reason ? ' · ' + words(p.reason) : '')
}

// Keep page boundaries and gaps in the original ID sequence visible, even under a type filter.
export function groupDecisions(items: EventRow[]) {
  const groups: EventRow[][] = []
  for (const row of items) {
    const group = groups.at(-1)
    const prev = group?.at(-1)
    if (
      group &&
      prev &&
      prev.kind === 'decision' &&
      row.kind === 'decision' &&
      prev.session &&
      prev.session === row.session &&
      prev.id === row.id + 1 &&
      row.seq != null &&
      prev.seq === row.seq + 1 &&
      row.payload.reason &&
      [
        'reason',
        'previous_route',
        'new_route',
        'target',
        'outcome',
        'connectivity',
        'operator_request',
      ].every((k) => prev.payload[k] === row.payload[k]) &&
      ['primary', 'backup'].every(
        (wan) => decision(prev).states[wan] === decision(row).states[wan],
      ) &&
      Date.parse(prev.at) >= Date.parse(row.at)
    ) {
      group.push(row)
    } else groups.push([row])
  }
  return groups
}

function DecisionGroup({ rows }: { rows: EventRow[] }) {
  const [open, setOpen] = useState(false)
  const first = rows.at(-1)!
  const last = rows[0]
  return (
    <details className="decision-group" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <Info />
        <span>
          {describe(last)} <b>{rows.length} occurrences</b>
          <small>
            Observed <time dateTime={first.at}>{stamp(first.at)}</time> –{' '}
            <time dateTime={last.at}>{stamp(last.at)}</time>
          </small>
        </span>
        <ChevronRight />
      </summary>
      {open && (
        <div className="occurrences">
          {rows.map((e) => (
            <RecordDetails key={e.id} e={e} />
          ))}
        </div>
      )}
    </details>
  )
}

function RecordDetails({ e }: { e: EventRow }) {
  const route = ['failover', 'failback', 'manual_route'].includes(e.kind)
  const Icon = route
    ? ArrowLeftRight
    : e.kind === 'health'
      ? Activity
      : e.kind.startsWith('operator')
        ? Terminal
        : Info
  return (
    <details data-kind={e.kind}>
      <summary>
        <Icon className={route ? 'route-event' : e.kind === 'health' ? String(e.payload.to) : ''} />
        <span>
          {describe(e)}
          <time dateTime={e.at}>{stamp(e.at)}</time>
        </span>
        <ChevronRight />
      </summary>
      <div className="event-detail">
        <dl>
          {eventFacts(e).map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <details className="technical">
          <summary>Technical JSON · Event #{e.id}</summary>
          <pre>{JSON.stringify(e, null, 2)}</pre>
        </details>
      </div>
    </details>
  )
}

export function Events({
  overview = false,
  feed,
}: {
  overview?: boolean
  feed: ReturnType<typeof useEvents>
}) {
  const { page, error, retry } = feed
  return (
    <section className="panel events">
      <div className="panel-head">
        <PanelTitle icon={History}>{overview ? 'Recent events' : 'Event history'}</PanelTitle>
        {overview ? (
          <a href="#/events">
            Events <ArrowUpRight />
          </a>
        ) : (
          <span>Newest recorded first</span>
        )}
      </div>
      {error ? (
        <p role="alert">
          Events unavailable. <button onClick={retry}>Retry</button>
        </p>
      ) : !page ? (
        <p>{feed.online ? 'Loading events…' : 'Waiting for backend'}</p>
      ) : !page.items.length ? (
        <p>No matching events in this range.</p>
      ) : (
        groupDecisions(page.items)
          .slice(0, overview ? 7 : undefined)
          .map((rows) =>
            rows.length === 1 ? (
              <RecordDetails key={rows[0].id} e={rows[0]} />
            ) : (
              <DecisionGroup key={rows.at(-1)!.id} rows={rows} />
            ),
          )
      )}
    </section>
  )
}

export function EventHistory({ data }: { data?: Status }) {
  const [range, setRange] = useState<Range>(1440)
  const [kind, setKind] = useState('')
  const [stack, setStack] = useState<{ cursor: number; p: Period }[]>([])
  const feed = useEvents(data, range, kind, 20, stack.at(-1))
  const page = feed.page
  return (
    <div className="archive">
      <div className="filters">
        <RangePicker
          range={range}
          change={(v) => {
            setRange(v)
            setStack([])
          }}
        />
        {page && !feed.error && (
          <CsvButton key={kind + JSON.stringify(range)} resource="events" p={page.p} kind={kind} />
        )}
        <label>
          Type{' '}
          <select
            value={kind}
            onChange={(e) => {
              setKind(e.target.value)
              setStack([])
            }}
          >
            <option value="">All events</option>
            {Object.entries(kinds).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!data && <p>Disconnected · history updates paused</p>}
      <Events feed={feed} />
      <div className="pager">
        <button disabled={!stack.length} onClick={() => setStack(stack.slice(0, -1))}>
          Newer
        </button>
        Page {stack.length + 1}
        <button
          disabled={!page?.next_cursor || feed.error}
          onClick={() =>
            page?.next_cursor && setStack([...stack, { cursor: page.next_cursor, p: page.p }])
          }
        >
          Older
        </button>
      </div>
    </div>
  )
}
