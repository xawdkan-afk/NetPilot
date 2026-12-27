import { useEffect, useState } from 'react'
import type { Fault, Status, Wan } from './status'

export type Settings = {
  revision: string
  monitor: { interval: number; timeout: number; latency_ms: number; loss_percent: number }
  policy: {
    failures: number
    eligible: number
    recovery: number
    hold_down: number
    auto_failback: boolean
    degraded_unhealthy: boolean
  }
}
type Configuration = {
  requested: Settings
  observed: Settings | null
  defaults: Settings
  applied: boolean
}
type Result = {
  id: string
  kind: Kind
  outcome: string
  result?: { reason?: string; detail?: string; new_route?: string }
}
type Profile = Fault & { wan: Wan | 'all'; revision: number }
type Kind = 'simulate' | 'verify-route' | 'request-failback'
class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}
async function request<T>(
  path: string,
  token = '',
  method = 'GET',
  value?: unknown,
  session?: string | null,
): Promise<T> {
  const response = await fetch('/api/' + path, {
    method,
    signal: AbortSignal.timeout(6000),
    cache: 'no-store',
    credentials: 'omit',
    redirect: 'error',
    headers: {
      ...(token ? { Authorization: 'Bearer ' + token } : {}),
      ...(value ? { 'Content-Type': 'application/json' } : {}),
      ...(session ? { 'X-NetPilot-Session': session } : {}),
    },
    body: value ? JSON.stringify(value) : undefined,
  })
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : 'Request rejected (' + response.status + ')',
    )
  }
  return response.json()
}
export function useOperator(data: Status | undefined, visible: boolean) {
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [problem, setProblem] = useState('')
  const [config, setConfig] = useState<Configuration>()
  const [configError, setConfigError] = useState(false)
  const [refresh, reload] = useState(0)
  const [tracking, track] = useState<string>()
  const online = !!data
  const revision = data?.saved_revision
  const applied = data?.applied_revision
  const actionId = tracking || data?.pending_action

  useEffect(() => {
    if (!visible || !online) return
    let active = true
    request<Configuration>('config')
      .then((c) => {
        if (!c?.requested || !c.defaults) throw Error('Invalid configuration')
        if (active) {
          setConfig(c)
          setConfigError(false)
        }
      })
      .catch(() => {
        if (active) setConfigError(true)
      })
    return () => {
      active = false
    }
  }, [visible, online, revision, applied, refresh])
  useEffect(() => {
    if (!tracking || !online) return
    let active = true
    request<Result>('actions/' + tracking)
      .then((r) => {
        if (!active) return
        if (['requested', 'dispatched'].includes(r.outcome)) return
        track(undefined)
        const result = r.result
        const info =
          r.outcome === 'confirmed'
            ? r.kind === 'simulate'
              ? 'lab profile verified'
              : 'selected ' + result?.new_route
            : result?.detail || result?.reason
        const text = 'Action ' + r.outcome + (info ? ' · ' + info.replaceAll('_', ' ') : '')
        if (r.outcome === 'confirmed') {
          setProblem('')
          setMessage(text)
        } else {
          setMessage('')
          setProblem(text)
        }
      })
      .catch((err) => {
        if (!active) return
        setProblem('Outcome unavailable. Check event history before retrying.')
        if (err instanceof ApiError && err.status === 404) track(undefined)
      })
    return () => {
      active = false
    }
  }, [tracking, online, data?.latest_event_id, data?.pending_action, refresh])

  async function execute(fn: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setMessage('')
    setProblem('')
    try {
      await fn()
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) setToken('')
        if (err.status === 409) reload((n) => n + 1)
        setProblem(err.message)
      } else setProblem('Response interrupted. Check the applied state before retrying.')
    } finally {
      setBusy(false)
    }
  }
  const locked = !token || !data || busy || !!actionId
  const unavailable = locked || data.stale || !data.active_route || data.controller !== 'running'
  const reason = !data
    ? 'Backend unavailable'
    : !token
      ? 'Unlock with the local operator token.'
      : actionId
        ? 'Operator action pending'
        : data.controller !== 'running' || data.stale
          ? 'Waiting for a fresh controller round'
          : !data.active_route
            ? 'Route unavailable'
            : ''
  function act(kind: Kind, question: string, profile?: Profile) {
    if (unavailable || !window.confirm(question)) return
    const id = crypto.randomUUID()
    void execute(async () => {
      try {
        await request<Result>('actions', token, 'POST', { id, kind, profile }, data?.session)
        track(id)
      } catch (err) {
        if (!(err instanceof ApiError)) track(id)
        throw err
      }
    })
  }
  function save(value: Settings, afterSave?: (s: Settings) => void) {
    if (
      locked ||
      !window.confirm('Save this policy? Changes can affect routing and restart qualification.')
    )
      return
    void execute(async () => {
      const saved = await request<Settings>('config', token, 'PUT', value)
      setConfig((c) => c && { ...c, requested: saved, applied: false })
      afterSave?.(saved)
      setMessage('Saved revision ' + saved.revision.slice(0, 8))
      reload((n) => n + 1)
    })
  }
  return {
    data,
    config,
    configError,
    busy,
    message,
    problem,
    locked,
    unavailable,
    reason,
    act,
    save,
    tracking,
    retry: () => reload((n) => n + 1),
    authenticated: !!token,
    lock: () => {
      setToken('')
      setMessage('')
      setProblem('')
    },
    unlock: (value: string) =>
      execute(async () => {
        const auth = await request<{ authenticated: boolean }>('operator', value)
        if (auth.authenticated) setToken(value)
      }),
  }
}
export type Operator = ReturnType<typeof useOperator>
