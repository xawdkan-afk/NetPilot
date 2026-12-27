import { protocols, type Sample } from './status'
import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

export function PanelTitle({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <h2>
      <Icon />
      {children}
    </h2>
  )
}

const labels: Record<string, string> = {
  absent: 'Not set up',
  present: 'Present',
  partial: 'Partial',
  connected: 'Connected',
  offline: 'Offline',
  running: 'Running',
  starting: 'Starting',
  stale: 'Stale',
  primary: 'Primary WAN',
  backup: 'Backup WAN',
  healthy: 'Healthy',
  down: 'Down',
  degraded: 'Degraded',
  unknown: 'Unknown',
}
export function Indicator({ value }: { value?: string }) {
  return (
    <span className={'indicator ' + (value ?? '')}>
      {value ? (labels[value] ?? value) : 'Unavailable'}
    </span>
  )
}

export function Metric({ value, unit }: { value?: number | null; unit: string }) {
  return (
    <span className="metric">
      {value == null ? <span aria-label="Unavailable">—</span> : Number(value.toFixed(3))}
      <small>{unit}</small>
    </span>
  )
}

export function Empty({
  icon: Icon,
  title,
  children,
}: {
  icon: LucideIcon
  title: string
  children: ReactNode
}) {
  return (
    <div className="empty">
      <Icon />
      <strong>{title}</strong>
      <span>{children}</span>
    </div>
  )
}

export function Protocols({ sample }: { sample?: Sample }) {
  return (
    <div className="protocols">
      {protocols.map((p) => (
        <span key={p} className={sample?.[p].status}>
          {p.toUpperCase()} <b>{sample?.[p].status ?? '—'}</b>
        </span>
      ))}
    </div>
  )
}
