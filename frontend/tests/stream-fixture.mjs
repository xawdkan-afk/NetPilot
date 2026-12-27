// Synthetic loopback-only SSE source for browser tests. Never touches NetPilot storage.
import { createServer } from 'node:http'
import { once } from 'node:events'
let stream
let round = 0
const offline = {
  controller: 'offline',
  laboratory: 'absent',
  session: null,
  round: null,
  stale: true,
  observed_at: null,
  active_route: null,
  wans: {},
}
const server = createServer((req, res) => {
  if (req.url === '/api/live') {
    stream = res
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    write(offline)
  } else {
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify(offline))
  }
})
server.listen(0, '127.0.0.1')
await once(server, 'listening')
export const url = 'http://127.0.0.1:' + server.address().port
function write(value) {
  stream.write('event: status\ndata: ' + JSON.stringify(value) + '\n\n')
}
export function send(active_route, state) {
  function sample(n, state) {
    const ok = state === 'healthy'
    const status = ok ? 'ok' : 'timeout'
    return {
      state,
      interface: 'r-w' + n,
      target: '10.77.' + n + '.2',
      completed_at: new Date().toISOString(),
      reasons: ok ? [] : ['icmp.no_replies'],
      icmp: { status, mean_rtt_ms: ok ? 0.052 : null, loss_percent: ok ? 0 : 100 },
      dns: { status },
      http: { status },
    }
  }
  write({
    controller: 'running',
    laboratory: 'connected',
    session: 'fixture',
    round: ++round,
    interval_s: 10,
    stale: false,
    observed_at: new Date().toISOString(),
    active_route,
    wans: { primary: sample(1, state), backup: sample(2, 'healthy') },
    policy: { failures: 3, recovery: 6, eligible: 3 },
    healthy_streak: { primary: state === 'healthy' ? 1 : 0, backup: 4 },
    unhealthy_streak: { primary: state === 'down' ? 1 : 0, backup: 0 },
    backup_qualified: true,
    hold_remaining_s: 2,
  })
}
export function disconnect() {
  write(offline)
}
export function close() {
  server.closeAllConnections()
  server.close()
}
