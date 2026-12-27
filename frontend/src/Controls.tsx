import { useState, useId } from 'react'
import { FlaskConical, Lock, Settings2, Unlock } from 'lucide-react'
import type { Operator, Settings } from './operator'
import { paths, type Wan } from './status'
import { PanelTitle } from './ui'

function Access({ op }: { op: Operator }) {
  return (
    <div className="access">
      {op.authenticated ? (
        <div>
          <span>
            <Unlock /> Operator unlocked
          </span>
          <button disabled={op.busy} onClick={op.lock}>
            Lock
          </button>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const form = e.currentTarget
            const token = String(new FormData(form).get('operator')).trim()
            form.reset()
            if (token) void op.unlock(token)
          }}
        >
          <input
            type="password"
            required
            autoComplete="off"
            name="operator"
            aria-label="Operator token"
            placeholder="Operator token"
          />
          <button disabled={op.busy || !op.data}>
            <Lock />
            Unlock
          </button>
        </form>
      )}
      <div role="status" className="feedback">
        {op.busy ? (
          'Sending request…'
        ) : op.problem ? (
          <span role="alert">{op.problem}</span>
        ) : (
          op.reason || op.message
        )}
        {op.tracking && op.problem && <button onClick={op.retry}>Check result</button>}
      </div>
    </div>
  )
}

const presets = [
  ['High latency', 250, 0],
  ['Packet loss', 0, 40],
  ['Unstable connection', 150, 20],
  ['Complete outage', 0, 100],
  ['Restore normal', 0, 0],
] as const

type Draft = { delay_ms: string; loss_percent: string }

function FaultEditor({ wan, op }: { wan: Wan; op: Operator }) {
  const prefix = useId()
  // Keep only unsent input through a stale round. Applied values always come from live status.
  const [edit, setEdit] = useState<{ revision: number; values: Draft }>()
  const sim = op.data?.simulation
  if (!sim) return null
  const { revision, profiles } = sim
  const current = profiles[wan]
  const draft =
    edit?.revision === revision
      ? edit.values
      : {
          delay_ms: String(current.delay_ms),
          loss_percent: String(current.loss_percent),
        }
  const setDraft = (values: Draft) => setEdit({ revision, values })
  const delay_ms = Number(draft.delay_ms),
    loss_percent = Number(draft.loss_percent)
  const invalid =
    !draft.delay_ms ||
    !draft.loss_percent ||
    ![delay_ms, loss_percent].every(Number.isInteger) ||
    delay_ms < 0 ||
    delay_ms > 2000 ||
    loss_percent < 0 ||
    loss_percent > 100
  const changed = delay_ms !== current.delay_ms || loss_percent !== current.loss_percent
  const apply = (delay_ms: number, loss_percent: number) =>
    op.act(
      'simulate',
      'Apply ' +
        delay_ms +
        ' ms delay and ' +
        loss_percent +
        '% loss to the ' +
        wan +
        ' lab WAN? This can interrupt lab traffic.',
      { wan, revision, delay_ms, loss_percent },
    )
  return (
    <fieldset disabled={op.unavailable}>
      <legend>{changed ? 'Pending edits' : 'Impairment settings'}</legend>
      <label className="preset">
        Preset
        <select
          value={
            presets.find(
              ([, ms, pct]) => !invalid && ms === delay_ms && pct === loss_percent,
            )?.[0] ?? ''
          }
          onChange={(e) => {
            const preset = presets.find(([name]) => name === e.target.value)
            if (preset) setDraft({ delay_ms: String(preset[1]), loss_percent: String(preset[2]) })
          }}
        >
          <option value="" disabled>
            Custom settings
          </option>
          {presets.map(([name, ms, pct]) => (
            <option key={name} value={name}>
              {name} · {ms} ms / {pct}%
            </option>
          ))}
        </select>
      </label>
      {(['delay_ms', 'loss_percent'] as const).map((key) => {
        const delay = key === 'delay_ms',
          label = delay ? 'Delay (ms)' : 'Loss (%)'
        const update = (v: string) => setDraft({ ...draft, [key]: v })
        return (
          <div className="adjust" key={key}>
            <label htmlFor={prefix + key}>{label}</label>
            <input
              type="range"
              aria-label={label + ' slider'}
              min={0}
              max={delay ? 2000 : 100}
              step="1"
              value={draft[key]}
              onChange={(e) => update(e.target.value)}
            />
            <input
              type="number"
              required
              id={prefix + key}
              min={0}
              max={delay ? 2000 : 100}
              value={draft[key]}
              onChange={(e) => update(e.target.value)}
            />
            <button
              disabled={!current[key]}
              onClick={() => apply(delay ? 0 : current.delay_ms, delay ? current.loss_percent : 0)}
            >
              Remove {delay ? 'delay' : 'loss'}
            </button>
          </div>
        )
      })}
      {invalid && <p role="alert">Enter whole numbers from 0–2000 ms and 0–100%.</p>}
      <div className="buttons">
        <button
          className="save"
          disabled={invalid || !changed}
          onClick={() => apply(delay_ms, loss_percent)}
        >
          Apply settings
        </button>
        <button
          className="danger"
          disabled={current.loss_percent === 100}
          onClick={() => apply(0, 100)}
        >
          Outage
        </button>
        <button disabled={!current.delay_ms && !current.loss_percent} onClick={() => apply(0, 0)}>
          Restore
        </button>
      </div>
    </fieldset>
  )
}
export function Simulation({ op, presenting = false }: { op: Operator; presenting?: boolean }) {
  const [wan, select] = useState<Wan>('primary')
  const { data, unavailable, config } = op
  const sim = data?.simulation
  const block = data?.failback_block
  const applied = config?.requested
  return (
    <section
      id={presenting ? 'presentation-lab' : 'simulation'}
      tabIndex={-1}
      aria-label="Isolated WAN controls"
      className="panel controls simulation"
    >
      <div className="panel-head">
        <PanelTitle icon={FlaskConical}>Simulation Lab</PanelTitle>
        <span>Isolated WANs</span>
      </div>
      <Access op={op} />
      <div className="lab-controls">
        <div className="wan-choices">
          {paths.map((w) => {
            const f = sim?.profiles[w]
            return (
              <button key={w} aria-pressed={wan === w} onClick={() => select(w)}>
                <strong className={w}>{w === 'primary' ? 'Primary' : 'Backup'} WAN</strong>
                <small>
                  {f
                    ? 'Applied · ' + f.delay_ms + ' ms / ' + f.loss_percent + '%'
                    : 'Applied · unavailable'}
                </small>
              </button>
            )
          })}
        </div>
        <FaultEditor key={data?.session + ':' + wan} wan={wan} op={op} />
        {sim ? (
          <button
            className="reset"
            disabled={unavailable}
            onClick={() =>
              op.act(
                'simulate',
                'Remove all delay and loss on both lab WANs? The route remains under controller control.',
                { wan: 'all', revision: sim.revision, delay_ms: 0, loss_percent: 0 },
              )
            }
          >
            Reset all faults
          </button>
        ) : (
          <p>
            Simulation unavailable. Start the installed controller with{' '}
            <code>--api --simulation</code> and wait for a fresh round.
          </p>
        )}
        <h3>Routing</h3>
        <div className="buttons">
          <button
            disabled={unavailable}
            onClick={() =>
              op.act('verify-route', 'Verify the selected route on the next controller round?')
            }
          >
            Verify route
          </button>
          <button
            disabled={unavailable || block !== null}
            onClick={() =>
              op.act(
                'request-failback',
                'Request a return to primary? The controller will check eligibility again.',
              )
            }
          >
            Request failback
          </button>
        </div>
        <p>Failback · {block ?? (block === null ? 'Eligible for recheck' : 'Unavailable')}</p>
        {applied && (
          <label className="check">
            <input
              type="checkbox"
              role="switch"
              checked={applied.policy.auto_failback}
              disabled={op.locked || op.configError || applied.revision !== data?.saved_revision}
              onChange={(e) =>
                op.save({
                  ...applied,
                  policy: { ...applied.policy, auto_failback: e.target.checked },
                })
              }
            />
            Automatic failback <b aria-hidden="true"></b>{' '}
            <small>{data?.applied_revision === applied.revision ? 'Applied' : 'Saved'}</small>
          </label>
        )}
      </div>
    </section>
  )
}

const monitor = [
  ['interval', 'Monitoring interval', 'Seconds between rounds', 0.25, 3600, 'any'],
  ['timeout', 'Probe timeout', 'Seconds per protocol', 1, 60, 1],
  ['latency_ms', 'Latency threshold', 'Degraded at or above this RTT in ms', 0, undefined, 'any'],
  ['loss_percent', 'Packet loss threshold', 'Degraded at or above this loss in %', 0, 100, 'any'],
] as const
const policy = [
  ['failures', 'Failure rounds', 'Consecutive unhealthy active rounds', 1, 10000, 1],
  ['eligible', 'Alternate eligibility', 'Consecutive healthy standby rounds', 1, 10000, 1],
  ['recovery', 'Primary recovery', 'Healthy primary rounds for a return', 1, 10000, 1],
  ['hold_down', 'Hold-down', 'Minimum wait in seconds', 0, 86400, 'any'],
] as const
function PolicyForm({ op }: { op: Operator }) {
  const { requested, defaults, observed } = op.config!
  const [initial, setInitial] = useState(requested)
  const [dirty, setDirty] = useState(false)
  const [version, reset] = useState(0)
  const conflict = dirty && initial.revision !== requested.revision
  const base = dirty ? initial : requested
  function replace(value: Settings, edited: boolean) {
    setInitial(value)
    setDirty(edited)
    reset((n) => n + 1)
  }
  const applied = op.data?.applied_revision === requested.revision
  return (
    <form
      key={version + base.revision}
      onChange={() => {
        if (!dirty) {
          setInitial(requested)
          setDirty(true)
        }
      }}
      onSubmit={(e) => {
        e.preventDefault()
        if (conflict || op.locked || op.configError) return
        const f = new FormData(e.currentTarget)
        const next = structuredClone(base)
        for (const [key] of monitor) next.monitor[key] = Number(f.get(key))
        for (const [key] of policy) next.policy[key] = Number(f.get(key))
        next.policy.auto_failback = f.has('auto_failback')
        next.policy.degraded_unhealthy = f.has('degraded_unhealthy')
        op.save(next, (saved) => replace(saved, false))
      }}
    >
      <div className="revision">
        Saved {requested.revision.slice(0, 8)} ·{' '}
        {applied
          ? 'Controller applied'
          : op.data?.controller === 'offline'
            ? 'Controller offline'
            : 'Awaiting controller'}
        {dirty && <strong>Unsaved edits</strong>}
      </div>
      {conflict && <p role="alert">Saved revision changed. Cancel to load the latest settings.</p>}
      <div className="policy-grid">
        {(['monitor', 'policy'] as const).map((section) => (
          <fieldset key={section} disabled={op.locked || op.configError}>
            <legend>{section === 'monitor' ? 'Monitoring' : 'Routing policy'}</legend>
            {(section === 'monitor' ? monitor : policy).map(
              ([key, label, description, min, max, step]) => {
                const current = { ...base.monitor, ...base.policy }[key]
                const actual = observed && { ...observed.monitor, ...observed.policy }[key]
                return (
                  <label className="setting" key={key}>
                    <span>
                      {label}
                      <small>{description}</small>
                      {!applied && actual != null && <small>Controller · {actual}</small>}
                    </span>
                    <input
                      name={key}
                      aria-label={label}
                      type="number"
                      required
                      min={min}
                      onInput={(e) => {
                        const node = e.currentTarget
                        node.setCustomValidity(
                          section === 'monitor' && min === 0 && node.valueAsNumber <= 0
                            ? 'Enter a positive threshold'
                            : '',
                        )
                      }}
                      max={max}
                      step={step}
                      defaultValue={current}
                    />
                  </label>
                )
              },
            )}
            {section === 'policy' &&
              (['auto_failback', 'degraded_unhealthy'] as const).map((k) => (
                <label className="check" key={k}>
                  <input type="checkbox" role="switch" name={k} defaultChecked={base.policy[k]} />
                  {k === 'auto_failback'
                    ? 'Automatically return to recovered primary'
                    : 'Count degraded rounds as unhealthy'}
                  <b aria-hidden="true"></b>
                </label>
              ))}
          </fieldset>
        ))}
      </div>
      <div className="buttons">
        <button
          type="submit"
          className="save"
          disabled={op.locked || !dirty || conflict || op.configError}
        >
          Save policy
        </button>
        <button type="button" disabled={op.busy} onClick={() => replace(requested, false)}>
          Cancel
        </button>
        <button
          type="button"
          disabled={op.locked || op.configError}
          onClick={() => replace({ ...defaults, revision: requested.revision }, true)}
        >
          Restore defaults
        </button>
      </div>
    </form>
  )
}

export function PolicyPage({ op }: { op: Operator }) {
  return (
    <section className="panel controls policy">
      <div className="panel-head">
        <PanelTitle icon={Settings2}>Controller settings</PanelTitle>
      </div>
      <Access op={op} />
      {op.configError && (
        <p role="alert">
          Cannot load configuration. <button onClick={op.retry}>Retry</button>
        </p>
      )}
      {op.config ? (
        <PolicyForm op={op} />
      ) : (
        !op.configError && <p>{op.data ? 'Loading configuration…' : 'Backend unavailable'}</p>
      )}
    </section>
  )
}
