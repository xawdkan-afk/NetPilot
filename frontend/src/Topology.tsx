import { useRef, useState, useEffect } from 'react'
import {
  ArrowDownUp,
  Fullscreen,
  Shrink,
  CircuitBoard,
  FlaskConical,
  Maximize2,
  Minimize2,
  Network,
  X,
  Route,
} from 'lucide-react'
import { paths, protocols, type Status, type Wan } from './status'
import { Simulation } from './Controls'
import type { Operator } from './operator'
import { switches, stamp, type useEvents } from './history'
import { describe } from './Events'
import { Indicator, PanelTitle, Metric, Protocols } from './ui'

type NodeType = 'client' | 'router' | Wan | 'service'

function Device({ kind }: { kind: NodeType }) {
  const cloud = kind === 'primary' || kind === 'backup'
  return (
    <svg
      className={'device ' + kind}
      viewBox="0 0 100 80"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinejoin="round"
      strokeLinecap="round"
      aria-hidden="true"
    >
      {cloud ? (
        <>
          <path fill="var(--panel)" d="M28 64C6 64 4 34 25 32C31 5 70 5 74 33C94 35 94 64 73 64Z" />
          <path
            fill="currentColor"
            fillOpacity=".14"
            d="M28 64C6 64 4 34 25 32C31 5 70 5 74 33C94 35 94 64 73 64Z"
          />
          <ArrowDownUp x="38" y="28" size="24" strokeWidth="2.2" />
        </>
      ) : kind === 'client' ? (
        <>
          <path fill="var(--raised)" d="M44 56h12l3 13H41Z" />
          <path d="M31 69h38" />
          <rect x="12" y="10" width="76" height="47" rx="5" fill="var(--raised)" />
          <path strokeWidth="3" d="M26 35h10l6-11 9 21 6-14 4 4h12" />
        </>
      ) : kind === 'router' ? (
        <>
          <path fill="#263d9d" stroke="#7194ff" d="m7 33 43 18 43-18v17L50 70 7 50Z" />
          <path stroke="#7194ff" fill="#4163dc" d="M7 33 50 13 93 33 50 53Z" />
          <path stroke="#b4ccff" d="M50 54v14" />
          <path
            stroke="white"
            strokeWidth="2.4"
            d="M28 33h44m-6-4 6 4-6 4m-32-8-6 4 6 4m16-14v20m-6-17 6-3 6 3M44 40l6 3 6-3"
          />
          <path stroke="#54d5ee" strokeWidth="3" d="M16 45v2m6 1v2m6 1v2" />
          <path stroke="#90afff" d="m61 55 21-10" />
        </>
      ) : (
        [12, 33, 54].map((y) => (
          <g key={y}>
            <rect x="19" y={y} width="62" height="16" rx="4" fill="var(--raised)" />
            <path d={`M28 ${y + 8}h14m21 0h1m7 0h1`} strokeWidth="3" />
          </g>
        ))
      )}
    </svg>
  )
}

const devices = [
  ['client', 'Client', '10.77.0.2'],
  ['router', 'NetPilot Router', '10.77.0.1'],
  ['primary', 'Primary WAN', '10.77.1.2'],
  ['backup', 'Backup WAN', '10.77.2.2'],
  ['service', 'Test services', '192.0.2.80'],
] as const

const roles = {
  client: 'Source of lab client traffic',
  router: 'Forwards client traffic over the selected WAN',
  primary: 'Preferred gateway · np-wan1',
  backup: 'Alternate gateway · np-wan2',
  service: 'Shared DNS and HTTP destination on both gateways',
}

function Details({ kind, data }: { kind: NodeType; data?: Status }) {
  const [, name, address] = devices.find(([key]) => key === kind)!
  const wan = kind === 'primary' || kind === 'backup' ? kind : null
  const active = data?.stale ? null : data?.active_route
  const sample = wan && !data?.stale ? data?.wans[wan] : undefined
  return (
    <>
      <h2>{name}</h2>
      <p>{roles[kind]}</p>
      <dl>
        <dt>Configured IP</dt>
        <dd>{address}</dd>
        {kind === 'client' && (
          <>
            <dt>Lab interface</dt>
            <dd>c-lan</dd>
          </>
        )}
        {kind === 'router' && (
          <>
            <dt>Controller</dt>
            <dd>
              <Indicator value={data?.controller} />
            </dd>
            <dt>Active route</dt>
            <dd>
              <Indicator value={active ?? undefined} />
            </dd>
          </>
        )}
        {wan && (
          <>
            <dt>Selection</dt>
            <dd>{active ? (wan === active ? 'Active' : 'Standby') : 'Unavailable'}</dd>
            <dt>Health</dt>
            <dd>
              <Indicator value={sample?.state} />
            </dd>
          </>
        )}
        {sample && (
          <>
            <dt>Router interface</dt>
            <dd>{sample.interface}</dd>
            <dt>Probe target</dt>
            <dd>{sample.target}</dd>
            <dt>Latency</dt>
            <dd>
              <Metric value={sample.icmp.mean_rtt_ms} unit="ms" />
            </dd>
            <dt>Packet loss</dt>
            <dd>
              <Metric value={sample.icmp.loss_percent} unit="%" />
            </dd>
            <dt>Last measurement</dt>
            <dd>{new Date(sample.completed_at).toLocaleString()}</dd>
          </>
        )}
      </dl>
      {sample && (
        <>
          <Protocols sample={sample} />
          {sample.reasons.length > 0 && <p className="reasons">{sample.reasons.join(' · ')}</p>}
        </>
      )}
      {kind === 'service' && (
        <p>
          DNS and HTTP checks probe each gateway directly. They do not verify client delivery to the
          shared address.
        </p>
      )}
    </>
  )
}

function Link({
  d,
  wan,
  active,
  flow,
  down,
}: {
  d: string
  wan?: Wan
  active: Wan | null
  down?: boolean
  flow: boolean
}) {
  const selected = active && (!wan || active === wan)
  const color = wan ?? active ?? ''
  return (
    <>
      <path className={color + (selected ? ' selected' : '') + (down ? ' failed' : '')} d={d} />
      {selected && flow && <path key={active} className={'packet ' + color} d={d} />}
    </>
  )
}

function Diagram({ data, active }: { data?: Status; active: Wan | null }) {
  const panel = useRef<HTMLDialogElement>(null)
  const [selected, setSelected] = useState<NodeType | null>(null)
  const sample = active ? data?.wans[active] : null
  const flow =
    !!sample &&
    (sample.state === 'healthy' || sample.state === 'degraded') &&
    protocols.every((key) => sample[key].status === 'ok')
  return (
    <>
      <div
        className="diagram"
        role="group"
        aria-label="Configured lab topology"
        data-route={active ?? 'unavailable'}
        data-round={data?.round}
        data-session={data?.session}
      >
        <svg
          className="links mobile"
          viewBox="0 0 100 440"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <Link active={active} flow={flow} d="M24 52H76 M76 127V150 M50 314V351" />
          <Link
            active={active}
            flow={flow}
            wan="primary"
            down={!data?.stale && data?.wans.primary?.state === 'down'}
            d="M76 150 H28 Q24 150 24 160 V207 M24 296 V298 Q24 304 28 304 H46 Q50 304 50 314"
          />
          <Link
            active={active}
            flow={flow}
            wan="backup"
            down={!data?.stale && data?.wans.backup?.state === 'down'}
            d="M76 150 V207 M76 296 V298 Q76 304 72 304 H54 Q50 304 50 314"
          />
        </svg>
        <svg className="links" viewBox="0 0 1000 320" preserveAspectRatio="none" aria-hidden="true">
          <Link active={active} flow={flow} d="M110 137H429 M809 137H900" />
          {paths.map((w, i) => {
            const y = i ? 218 : 60
            return (
              <Link
                key={w}
                wan={w}
                down={!data?.stale && data?.wans[w]?.state === 'down'}
                active={active}
                flow={flow}
                d={`M429 137Q451 137 451 ${137 + (i ? 22 : -22)}V${y + (i ? -22 : 22)}Q451 ${y} 473 ${y}H765Q787 ${y} 787 ${y + (i ? -22 : 22)}V${137 + (i ? 22 : -22)}Q787 137 809 137`}
              />
            )
          })}
        </svg>
        {devices.map(([kind, name, address]) => {
          const wan = kind === 'primary' || kind === 'backup' ? kind : null
          const health = wan && !data?.stale ? data?.wans[wan]?.state : undefined
          return (
            <button
              className={'node ' + kind}
              key={kind}
              aria-haspopup="dialog"
              data-health={health ?? 'unavailable'}
              onClick={() => {
                setSelected(kind)
                panel.current?.showModal()
              }}
            >
              <Device kind={kind} />
              <strong>{name}</strong>
              <code>{address}</code>
              {wan && <Indicator value={health} />}
            </button>
          )
        })}
      </div>
      <dialog
        className="details"
        onClose={() => setSelected(null)}
        ref={panel}
        aria-label="Device details"
      >
        <button className="icon" aria-label="Close details" onClick={() => panel.current?.close()}>
          <X />
        </button>
        {selected && <Details kind={selected} data={data} />}
      </dialog>
    </>
  )
}

function Progress({ data }: { data?: Status }) {
  const live = data?.stale ? undefined : data
  const policy = live?.policy
  const route = live?.active_route
  const hold = live?.hold_remaining_s
  if (!live?.healthy_streak && !live?.unhealthy_streak && hold == null)
    return (
      <div className="progress pending" role="status">
        {live?.controller === 'running'
          ? 'Waiting for the next controller evaluation'
          : 'Progress unavailable without fresh controller data'}
      </div>
    )
  function count(current?: number, required?: number) {
    return current == null || required == null
      ? '—'
      : Math.min(current, required) + ' / ' + required
  }
  return (
    <div className="progress" role="group" aria-label="Last controller evaluation">
      <div>
        Active failures
        <strong>
          {count(route ? live?.unhealthy_streak?.[route] : undefined, policy?.failures)}
        </strong>
      </div>
      <div>
        Backup health eligibility
        <strong>
          {count(live?.healthy_streak?.backup, policy?.eligible)}
          {live?.backup_qualified != null && (
            <small>{live.backup_qualified ? 'Qualified' : 'Pending'}</small>
          )}
        </strong>
      </div>
      <div>
        Primary recovery<strong>{count(live?.healthy_streak?.primary, policy?.recovery)}</strong>
      </div>
      <div>
        Hold-down<strong>{hold == null ? '—' : Math.ceil(hold * 10) / 10 + ' s'}</strong>
      </div>
    </div>
  )
}

export function Topology({
  data,
  op,
  feed,
  present,
  presenting,
  banner,
}: {
  banner: React.ReactNode
  data?: Status
  op: Operator
  feed: ReturnType<typeof useEvents>
  presenting: boolean
  present: (open: boolean) => void
}) {
  const [controls, toggle] = useState(false)
  const [full, setFull] = useState(false)
  const [denied, deny] = useState(false)
  const recent = switches(feed.page?.items ?? []).slice(0, 2)
  useEffect(() => {
    function changed() {
      setFull(!!document.fullscreenElement)
    }
    document.addEventListener('fullscreenchange', changed)
    return () => document.removeEventListener('fullscreenchange', changed)
  }, [])
  async function fullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await document.documentElement.requestFullscreen()
    } catch {
      deny(true)
    }
  }
  const dialog = useRef<HTMLDialogElement>(null)
  const active = data && !data.stale ? data.active_route : null
  const monitoring =
    !data || data.controller === 'offline'
      ? 'Offline'
      : data.controller === 'starting'
        ? 'Starting'
        : data.stale
          ? 'Stale'
          : 'Live'
  const heading = (expanded: boolean) => (
    <div className="panel-head">
      {expanded ? (
        <div className="stage-brand">
          <span className="brand">
            <img src="/pilot.svg" alt="" />
            NetPilot
          </span>
          <span role="status" className={'monitor-state ' + monitoring.toLowerCase()}>
            <span className="indicator">{monitoring}</span> monitoring
          </span>
        </div>
      ) : (
        <PanelTitle icon={Network}>Network topology</PanelTitle>
      )}
      {expanded ? (
        <div className="present-tools">
          <button
            className="lab-toggle"
            aria-label="Simulation Lab"
            aria-expanded={controls}
            onClick={() => toggle(!controls)}
          >
            <FlaskConical />
            <span>Simulation Lab</span>
          </button>
          {document.fullscreenEnabled && !denied && (
            <button
              className="icon"
              aria-label={full ? 'Exit fullscreen' : 'Fullscreen'}
              onClick={fullscreen}
            >
              {full ? <Shrink /> : <Fullscreen />}
            </button>
          )}
        </div>
      ) : (
        <div className="legend">
          <span className="primary">Primary WAN</span>
          <span className="backup">Backup WAN</span>
        </div>
      )}
      <button
        className="icon"
        aria-label={expanded ? 'Close topology' : 'Expand topology'}
        onClick={() => {
          if (expanded) dialog.current?.close()
          else {
            present(true)
            dialog.current?.showModal()
          }
        }}
      >
        {expanded ? <Minimize2 /> : <Maximize2 />}
      </button>
    </div>
  )
  const summary = (
    <div className="summary">
      <div>
        <FlaskConical />
        Laboratory
        <Indicator value={data?.laboratory} />
      </div>
      <div>
        <CircuitBoard />
        Controller
        <Indicator value={data?.controller} />
      </div>
      <div>
        <Route />
        Active route
        <Indicator value={active || undefined} />
      </div>
    </div>
  )
  return (
    <section className="panel topology">
      {heading(false)}
      <Diagram data={data} active={active} />
      {summary}
      <Progress data={data} />
      <dialog
        className="present"
        ref={dialog}
        aria-label="Expanded network topology"
        onClose={() => {
          toggle(false)
          present(false)
          if (document.fullscreenElement) void document.exitFullscreen().catch(() => {})
        }}
      >
        {heading(true)}
        {presenting && banner}
        <div className={controls ? 'stage with-controls' : 'stage'}>
          <div className="stage-main">
            {presenting && (
              <div className="stage-readings">
                <strong>
                  Active route <Indicator value={active ?? undefined} />
                </strong>
                {paths.map((w) => {
                  const item = data && !data.stale ? data.wans[w] : undefined
                  return (
                    <div key={w}>
                      <b className={w}>{w === 'primary' ? 'Primary' : 'Backup'}</b>
                      <span>
                        RTT <Metric value={item?.icmp.mean_rtt_ms} unit="ms" />
                      </span>
                      <span>
                        Packet loss <Metric value={item?.icmp.loss_percent} unit="%" />
                      </span>
                    </div>
                  )
                })}
              </div>
            )}
            <Diagram data={data} active={active} />
            <Progress data={data} />
            <div className="stage-events">
              <b>Recent switches · 24 h</b>
              {feed.error
                ? 'History unavailable'
                : !feed.page
                  ? 'Waiting for history'
                  : recent.length
                    ? recent.map((e) => (
                        <span key={e.id}>
                          {describe(e)} · {stamp(e.at)}
                        </span>
                      ))
                    : feed.page.markerError
                      ? 'Switch history incomplete'
                      : 'No confirmed switches'}
            </div>
          </div>
          {controls && <Simulation op={op} presenting />}
        </div>
      </dialog>
    </section>
  )
}
