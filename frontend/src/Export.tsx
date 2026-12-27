import { useEffect, useRef, useState } from 'react'
import { Download } from 'lucide-react'
import { csvExport } from './records'
import type { Period } from './history'

export function CsvButton({
  resource,
  p,
  kind = '',
  expected,
}: {
  resource: 'measurements' | 'events'
  p: Period
  kind?: string
  expected?: number
}) {
  const [state, set] = useState<'idle' | 'busy' | 'error'>('idle')
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])
  async function download() {
    if (request.current) {
      request.current.abort()
      return
    }
    const controller = new AbortController()
    request.current = controller
    set('busy')
    try {
      const blob = await csvExport(resource, p, controller.signal, kind, expected)
      controller.signal.throwIfAborted()
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download =
        ['NetPilot', resource, kind, new Date(p.start).toISOString().slice(0, 10)]
          .filter(Boolean)
          .join('-') + '.csv'
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 30000)
      set('idle')
    } catch {
      set(controller.signal.aborted ? 'idle' : 'error')
    } finally {
      request.current = null
    }
  }
  return (
    <>
      <button className="export" onClick={download}>
        <Download />
        {state === 'busy'
          ? 'Cancel ' + resource
          : (resource === 'events' ? 'Events' : 'Measurements') + ' CSV'}
      </button>
      {state === 'error' && <span role="alert">Export incomplete. Refresh and retry.</span>}
    </>
  )
}
