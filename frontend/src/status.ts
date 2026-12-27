import { useCallback, useEffect, useRef, useState } from 'react'

export const paths = ['primary', 'backup'] as const
export type Wan = (typeof paths)[number]
const labs = ['absent', 'partial', 'present', 'connected'] as const
const controllers = ['offline', 'stale', 'running', 'starting'] as const
const states = ['healthy', 'degraded', 'down', 'unknown'] as const
export const protocols = ['icmp', 'dns', 'http'] as const
const outcomes = ['ok', 'failed', 'timeout', 'unreachable', 'missing', 'error'] as const
type Probe = { status: (typeof outcomes)[number]; reason: string | null }
export type Sample = {
  interface: string
  target: string
  completed_at: string
  reasons: string[]
  dns: Probe
  http: Probe
  state: (typeof states)[number]
  icmp: Probe & {
    sent?: number | null
    received?: number | null
    mean_rtt_ms: number | null
    loss_percent: number | null
  }
}
export type Fault = { delay_ms: number; loss_percent: number }
export interface Status {
  simulation?: { revision: number; profiles: Record<Wan, Fault> } | null
  failback_block?: string | null
  pending_action?: string | null
  applied_revision?: string | null
  saved_revision?: string
  latest_event_id?: number | null
  session: string | null
  round: number | null
  interval_s: number | null
  healthy_streak: Record<Wan, number> | null
  unhealthy_streak: Record<Wan, number> | null
  policy: { failures: number; eligible: number; recovery: number; auto_failback: boolean } | null
  backup_qualified: boolean | null
  hold_remaining_s: number | null
  laboratory: (typeof labs)[number]
  controller: (typeof controllers)[number]
  active_route: Wan | null
  stale: boolean
  observed_at: string | null
  wans: Partial<Record<Wan, Sample>>
}
type Connection = 'Loading' | 'Online' | 'Offline' | 'Reconnecting' | 'Error'
type Snapshot = { connection: Connection; data?: Status; checked?: Date }

function metric(value: unknown) {
  return value === null || (typeof value === 'number' && Number.isFinite(value) && value >= 0)
}

export async function readStatus(signal: AbortSignal): Promise<Status> {
  const response = await fetch('/api/status', { signal, cache: 'no-store', credentials: 'omit' })
  if (
    response.status === 502 ||
    response.status === 504 ||
    (response.status === 500 && !(await response.text()))
  )
    throw new TypeError('Proxy offline')
  if (!response.ok) throw new Error('Status unavailable')
  return parseStatus(await response.json())
}

export function parseStatus(s: Status): Status {
  if (
    !s ||
    !labs.includes(s.laboratory) ||
    !controllers.includes(s.controller) ||
    typeof s.stale !== 'boolean' ||
    !(s.active_route === null || paths.includes(s.active_route)) ||
    !(s.session === null || typeof s.session === 'string') ||
    !(s.round === null || (Number.isSafeInteger(s.round) && s.round >= 0)) ||
    (!s.stale &&
      (!s.session ||
        !s.round ||
        s.controller !== 'running' ||
        !s.interval_s ||
        !Number.isFinite(s.interval_s) ||
        s.interval_s <= 0)) ||
    !s.wans ||
    typeof s.wans !== 'object' ||
    Array.isArray(s.wans) ||
    !(
      s.observed_at === null ||
      (typeof s.observed_at === 'string' && Number.isFinite(Date.parse(s.observed_at)))
    )
  )
    throw new Error('Invalid status')
  for (const path of paths) {
    const w = s.wans[path]
    if (w === undefined && s.stale) continue
    if (
      !w ||
      !states.includes(w.state) ||
      !protocols.every((key) => outcomes.includes(w[key]?.status)) ||
      typeof w.interface !== 'string' ||
      typeof w.target !== 'string' ||
      !Number.isFinite(Date.parse(w.completed_at)) ||
      !Array.isArray(w.reasons) ||
      !w.reasons.every((reason) => typeof reason === 'string') ||
      !metric(w.icmp?.mean_rtt_ms) ||
      !metric(w.icmp?.loss_percent)
    )
      throw new Error('Invalid sample')
  }
  return s
}

// One snapshot followed by one ordered stream per generation. Refresh replaces both.
export function subscribe(publish: (snapshot: Snapshot) => void) {
  let source: EventSource | undefined
  let request: AbortController | undefined
  let timer: number
  let watchdog: number
  let failures = 0
  let generation = 0
  let last: Status | undefined
  const retired = new Set<string>()

  function stop() {
    generation++
    request?.abort()
    source?.close()
    source = undefined
    window.clearTimeout(timer)
    window.clearTimeout(watchdog)
  }
  function retry(connection: Connection) {
    stop()
    publish({ connection })
    timer = window.setTimeout(connect, Math.min(1000 * 2 ** failures, 16000))
    failures = Math.min(4, failures + 1)
  }
  function receive(data: Status) {
    if (data.session && retired.has(data.session)) return
    if (data.session && last?.session === data.session) {
      if ((data.round ?? -1) < (last.round ?? -1)) return
      if (data.round === last.round && last.stale && !data.stale) return
    }
    if (data.session) {
      if (last?.session && data.session !== last.session) retired.add(last.session)
      last = data
    }
    publish({ connection: 'Online', data, checked: new Date() })
    window.clearTimeout(watchdog)
    if (!data.stale && data.interval_s) {
      watchdog = window.setTimeout(() => retry('Reconnecting'), data.interval_s * 2000 + 600)
    }
  }
  async function connect() {
    stop()
    const id = generation
    const controller = new AbortController()
    request = controller
    if (failures || last) publish({ connection: 'Reconnecting' })
    timer = window.setTimeout(() => controller.abort(), 4000)
    try {
      const data = await readStatus(controller.signal)
      if (id !== generation) return
      window.clearTimeout(timer)
      receive(data)
      source = new EventSource('/api/live')
      timer = window.setTimeout(() => retry('Offline'), 5000)
      source.addEventListener('status', (event) => {
        if (id !== generation) return
        try {
          const next = parseStatus(JSON.parse((event as MessageEvent).data))
          window.clearTimeout(timer)
          failures = 0
          receive(next)
        } catch {
          retry('Error')
        }
      })
      source.onerror = () => {
        if (id === generation) retry('Offline')
      }
    } catch (error) {
      if (id === generation)
        retry(controller.signal.aborted || error instanceof TypeError ? 'Offline' : 'Error')
    }
  }
  void connect()
  return {
    stop,
    refresh: () => {
      failures = 0
      void connect()
    },
  }
}

export function useStatus() {
  const [snapshot, setSnapshot] = useState<Snapshot>({ connection: 'Loading' })
  const run = useRef<() => void>(() => {})
  const refresh = useCallback(() => run.current(), [])
  useEffect(() => {
    const live = subscribe(setSnapshot)
    run.current = live.refresh
    return live.stop
  }, [])
  return { ...snapshot, refresh, busy: snapshot.connection === 'Loading' }
}
