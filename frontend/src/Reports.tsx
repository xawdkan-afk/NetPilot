import { flushSync } from 'react-dom'
import { useState, useEffect } from 'react'
import {
  Printer,
  FileChartColumn,
  ArrowLeftRight,
  Activity,
  ChartNoAxesCombined,
} from 'lucide-react'
import { RangePicker, describe } from './Events'
import { period, stamp, type Range, type Summary } from './history'
import { loadReport } from './records'
import { Plot, Legend } from './Charts'
import { CsvButton } from './Export'
import { paths } from './status'
import { PanelTitle, Indicator, Metric } from './ui'

type Snapshot = Awaited<ReturnType<typeof loadReport>>
const date = (t: number | string) =>
  new Date(t).toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
    timeZoneName: 'short',
  })

function Comparison({ snapshot: s }: { snapshot: Snapshot }) {
  const columns: [string, (w: Summary) => React.ReactNode][] = [
    ['Samples', (w) => w.samples],
    ['Minimum RTT', (w) => <Metric value={w.min_rtt_ms} unit="ms" />],
    ['Average RTT', (w) => <Metric value={w.mean_rtt_ms} unit="ms" />],
    ['Maximum RTT', (w) => <Metric value={w.max_rtt_ms} unit="ms" />],
    ['Average loss', (w) => <Metric value={w.mean_loss_percent} unit="%" />],
    ['Missing RTT / loss', (w) => w.missing_rtt + ' / ' + w.missing_loss],
  ]
  const states = ['healthy', 'degraded', 'down', 'unknown'] as const
  return (
    <div className="comparison">
      {[columns, states.map((state): (typeof columns)[number] => [state, (w) => w[state]])].map(
        (group, index) => (
          <section key={index}>
            <h3>{index ? 'Health observations' : 'WAN performance'}</h3>
            <table>
              <thead>
                <tr>
                  <th>{index ? 'State' : 'Metric'}</th>
                  <th className="primary">Primary</th>
                  <th className="backup">Backup</th>
                </tr>
              </thead>
              <tbody>
                {group.map(([name, get]) => (
                  <tr key={name}>
                    <th scope="row">{index ? <Indicator value={name} /> : name}</th>
                    {paths.map((w) => {
                      const item = s.report.wans[w]
                      return (
                        <td key={w} data-stat={w + '-' + name}>
                          {item ? get(item) : '—'}
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            {index === 1 && (
              <div className="coverage">
                {paths.map((w) => {
                  const item = s.report.wans[w]
                  return (
                    <p key={w}>
                      <b className={w}>{w === 'primary' ? 'Primary' : 'Backup'}</b>{' '}
                      {item
                        ? stamp(item.first_at) + ' – ' + stamp(item.last_at)
                        : 'No observations'}
                    </p>
                  )
                })}
              </div>
            )}
          </section>
        ),
      )}
    </div>
  )
}
function ReportBody({ snapshot: s }: { snapshot: Snapshot }) {
  const { counts: c, p, report, markers, highlights, rows } = s
  const [selected, select] = useState<(typeof rows)[number]>()
  const [printing, printMode] = useState(false)
  useEffect(() => {
    // Chromium calculates page breaks before the chart ResizeObserver fires.
    const before = () => flushSync(() => printMode(true))
    const after = () => printMode(false)
    window.addEventListener('beforeprint', before)
    window.addEventListener('afterprint', after)
    return () => {
      window.removeEventListener('beforeprint', before)
      window.removeEventListener('afterprint', after)
    }
  }, [])
  const affected = c.down + c.recovered + c.failover + c.failback
  return (
    <article className="report" data-samples={s.total} data-events={c.events}>
      <section className="panel sheet">
        <div className="report-title">
          <div>
            <div className="report-brand">
              <img src="/pilot.svg" alt="" />
              NetPilot <span>Emulated dual-WAN laboratory</span>
            </div>
            <h2>Network performance report</h2>
          </div>
          <div>Generated {date(s.generated)}</div>
        </div>
        <div className="report-period">
          {date(p.start)} – {date(p.end)}
        </div>
        <h3>Executive summary</h3>
        <p>
          {s.total
            ? s.total +
              ' WAN measurements across ' +
              Object.keys(report.wans).length +
              ' of 2 paths.'
            : 'No WAN measurements in this period.'}{' '}
          Recorded {c.down} {c.down === 1 ? 'transition' : 'transitions'} to down and {c.recovered}{' '}
          {c.recovered === 1 ? 'return' : 'returns'} to healthy.{' '}
          {report.collection_gaps
            ? c.missing + ' missing rounds reported.'
            : 'No collection gaps logged.'}
        </p>
        <div className="totals">
          {[
            ['Failovers', c.failover],
            ['Failbacks', c.failback],
            ['Collection gaps', report.collection_gaps],
            ['Operator requests', c.requests],
          ].map(([label, n]) => (
            <div key={label}>
              {label}
              <strong>{n}</strong>
            </div>
          ))}
        </div>
        <Comparison snapshot={s} />
        <div className="outcomes">
          <b>Operator results</b>{' '}
          {s.outcomes.size
            ? [...s.outcomes].map(([name, n]) => n + ' ' + name).join(' · ')
            : 'None recorded'}
        </div>
        <PanelTitle icon={ArrowLeftRight}>Route changes and recovery</PanelTitle>
        {!highlights.length ? (
          <p>No confirmed switches or outage and recovery transitions recorded.</p>
        ) : (
          <ol className="highlights">
            {highlights.map((e) => (
              <li key={e.id}>
                <time dateTime={e.at}>{stamp(e.at)}</time>
                <span>{describe(e)}</span>
                {e.seq != null && <small>Round {e.seq}</small>}
              </li>
            ))}
          </ol>
        )}
        {affected > highlights.length && (
          <p>
            Latest {highlights.length} of {affected} records by insertion order. Events CSV includes
            every row.
          </p>
        )}
      </section>
      <section className="panel sheet traces">
        <div className="chart-head">
          <PanelTitle icon={ChartNoAxesCombined}>Observed performance</PanelTitle>
          <Legend />
        </div>
        <p>
          {date(p.start)} – {date(p.end)}
        </p>
        {rows.length ? (
          <>
            {(['mean_rtt_ms', 'loss_percent', 'health'] as const).map((field, i) => (
              <div className="trace" key={field}>
                <h3>{['Round-trip latency · ms', 'Packet loss · %', 'WAN health'][i]}</h3>
                {i === 2 && (
                  <div className="health-key">
                    {['healthy', 'degraded', 'down', 'unknown'].map((v) => (
                      <Indicator key={v} value={v} />
                    ))}
                  </div>
                )}
                <Plot
                  printing={printing}
                  rows={rows}
                  events={markers}
                  field={field}
                  inspect={select}
                  compact={true}
                />
              </div>
            ))}
            {selected && (
              <div className="chosen" role="status">
                {stamp(selected.at)} · {selected.wan} · Round {selected.seq} ·{' '}
                {selected.payload.state} ·{' '}
                <Metric value={selected.payload.icmp.mean_rtt_ms} unit="ms" /> ·{' '}
                <Metric value={selected.payload.icmp.loss_percent} unit="%" />
              </div>
            )}
          </>
        ) : (
          <p>No measured series available.</p>
        )}
        <div className="method">
          <PanelTitle icon={Activity}>Coverage and limitations</PanelTitle>
          <p>
            Each WAN sample counts once. RTT statistics use round means. Loss is the mean of round
            percentages. Missing values are excluded and shown as dashes. The period includes the
            start and excludes the end.
          </p>
          <p>
            State counts describe observations only. Returns count recorded transitions from
            degraded or down to healthy. Logged gaps may omit offline time. No durations or
            continuous uptime are inferred.
          </p>
          <p>
            Charts span observations and switches.{' '}
            {s.dense ? 'Charts show a reduced selection. Statistics use every stored sample.' : ''}{' '}
            {report.switches > markers.length
              ? 'Only the latest 200 confirmed route markers are plotted.'
              : ''}{' '}
            Operator requests and results are counted at their own timestamps.
          </p>
        </div>
      </section>
    </article>
  )
}
export function Reports({ online }: { online: boolean }) {
  const [range, setRange] = useState<Range>(60)
  const [snapshot, set] = useState<Snapshot>()
  const [error, fail] = useState(false)
  const [version, retry] = useState(0)
  useEffect(() => {
    if (!online) return
    const controller = new AbortController()
    fail(false)
    set(undefined)
    loadReport(period(range), controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) set(result)
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true)
      })
    return () => controller.abort()
  }, [online, range, version])
  const ready = online && !error && snapshot
  return (
    <div className="reports">
      <div className="filters">
        <RangePicker
          range={range}
          change={(v) => {
            setRange(v)
            retry((n) => n + 1)
          }}
        />
        {ready && (
          <div className="exports">
            <CsvButton resource="measurements" p={ready.p} expected={ready.total} />
            <CsvButton resource="events" p={ready.p} expected={ready.counts.events} />
            <button className="export print" onClick={() => window.print()}>
              <Printer />
              Print / Save PDF
            </button>
          </div>
        )}
      </div>
      {ready ? (
        <ReportBody key={ready.generated} snapshot={ready} />
      ) : (
        <section className="panel empty" role={error ? 'alert' : 'status'}>
          <FileChartColumn />
          {!online ? (
            'Waiting for the backend'
          ) : error ? (
            <>
              <strong>Report unavailable or history changed</strong>
              <button className="export" onClick={() => retry((n) => n + 1)}>
                Retry
              </button>
            </>
          ) : (
            'Preparing report…'
          )}
        </section>
      )}
    </div>
  )
}
