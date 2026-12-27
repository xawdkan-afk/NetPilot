import { useEffect, useRef, useState } from 'react'
import { ArrowLeftRight, X } from 'lucide-react'
import { stamp, switches, type EventRow } from './history'
import { eventFacts, words } from './records'
import type { Status } from './status'

// Baseline each connection at its first snapshot. Neither history nor a route
// change by itself proves a new, controller-confirmed switch.
export function useRouteNotices(data?: Status, items?: EventRow[]) {
  const cursor = useRef<{ session: string; id: number } | null>(null)
  const [queue, setQueue] = useState<EventRow[]>([])
  useEffect(() => {
    if (!data?.session || data.stale || cursor.current?.session !== data.session) {
      cursor.current =
        data?.session && !data.stale
          ? { session: data.session, id: data.latest_event_id ?? 0 }
          : null
      setQueue((q) => (q.length ? [] : q))
      return
    }
    const latest = data.latest_event_id
    const seen = cursor.current.id
    if (!items || !latest || latest <= seen) return
    const fresh = switches(items).filter(
      (e) => e.session === data.session && e.id > seen && e.id <= latest,
    )
    cursor.current.id = Math.max(seen, ...items.filter((e) => e.id <= latest).map((e) => e.id))
    if (!fresh.length) return
    setQueue((q) => [...q, ...fresh.reverse()].slice(-4))
  }, [data, items])
  const event = queue[0]
  useEffect(() => {
    if (!event) return
    const timer = window.setTimeout(() => setQueue((q) => q.filter((e) => e !== event)), 10000)
    return () => window.clearTimeout(timer)
  }, [event])
  return { event, dismiss: () => setQueue((q) => q.slice(1)) }
}

export function RouteNotice({ event, dismiss }: ReturnType<typeof useRouteNotices>) {
  const reason = event && eventFacts(event).find(([key]) => key === 'Reason')?.[1]
  return (
    <div className="route-notice" role="status" aria-live="polite" aria-atomic="true">
      {event && (
        <div key={event.id} className={event.kind}>
          <ArrowLeftRight aria-hidden="true" />
          <div>
            <strong>{event.kind === 'failover' ? 'Failover' : 'Failback'} confirmed</strong>
            <span>
              {words(event.payload.previous_route)} → {words(event.payload.new_route)}
            </span>
            {reason && <p>{reason}</p>}
            <time dateTime={event.at}>{stamp(event.at)}</time>
          </div>
          <button className="icon" onClick={dismiss} aria-label="Dismiss route notification">
            <X />
          </button>
        </div>
      )}
    </div>
  )
}
