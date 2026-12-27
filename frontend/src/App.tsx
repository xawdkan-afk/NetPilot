import { Fragment, useEffect, useRef, useState } from 'react'
import { Activity, ArrowUpRight, Menu, Moon, RefreshCw, FlaskConical, Sun, X } from 'lucide-react'
import { useEvents } from './history'
import { useRouteNotices, RouteNotice } from './RouteNotice'
import { Reports } from './Reports'
import { Indicator, Metric, PanelTitle, Protocols } from './ui'
import { HistoryView } from './Charts'
import { EventHistory } from './Events'

import { useOperator } from './operator'
import { PolicyPage, Simulation } from './Controls'
import { Topology } from './Topology'
import { paths, useStatus, type Status } from './status'

const pages = ['Overview', 'Monitoring', 'Events', 'Policy', 'Reports']
const currentPage = () =>
  pages.find((page) => location.hash === '#/' + page.toLowerCase()) ?? pages[0]
const themeKey = 'netpilot.theme'

function Header({ page, connection }: { page: string; connection: string }) {
  const menu = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  const [light, setLight] = useState(() => {
    try {
      return localStorage.getItem(themeKey) === 'light'
    } catch {
      return false
    }
  })
  useEffect(() => {
    document.documentElement.dataset.theme = light ? 'light' : 'dark'
    try {
      localStorage.setItem(themeKey, light ? 'light' : 'dark')
    } catch {
      /* Private browsing */
    }
  }, [light])
  return (
    <header
      onKeyDown={(e) => {
        if (e.key === 'Escape' && open) {
          setOpen(false)
          menu.current?.focus()
        }
      }}
    >
      <div className="wrap header">
        <a href="#/overview" className="brand" onClick={() => setOpen(false)}>
          <img src="/pilot.svg" alt="" />
          NetPilot
        </a>
        <button
          ref={menu}
          className="icon menu"
          aria-label="Toggle navigation"
          aria-controls="pages"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? <X /> : <Menu />}
        </button>
        <nav id="pages" aria-label="Main" className={open ? 'opened' : ''}>
          {pages.map((name) => (
            <a
              key={name}
              href={'#/' + name.toLowerCase()}
              aria-current={page === name ? 'page' : undefined}
              onClick={() => setOpen(false)}
            >
              {name}
            </a>
          ))}
        </nav>
        <div className="connection" role="status" aria-label="Backend connection">
          <span>Backend</span> <Indicator value={connection} />
        </div>
        <button
          className="icon theme"
          onClick={() => setLight(!light)}
          aria-label={light ? 'Switch to dark mode' : 'Switch to light mode'}
        >
          {light ? <Moon /> : <Sun />}
        </button>
      </div>
    </header>
  )
}

function Performance({ data, overview }: { data?: Status; overview: boolean }) {
  return (
    <>
      <div className="panel-head">
        <PanelTitle icon={Activity}>WAN performance</PanelTitle>
        {overview && (
          <a href="#/monitoring">
            Monitoring <ArrowUpRight />
          </a>
        )}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Path</th>
              <th>Latency</th>
              <th>Loss</th>
              <th>Health</th>
            </tr>
          </thead>
          <tbody>
            {paths.map((path) => {
              const w = data?.stale ? undefined : data?.wans[path]
              return (
                <Fragment key={path}>
                  <tr>
                    <th scope="row">
                      <span className={'key ' + path} />
                      {path === 'primary' ? 'Primary' : 'Backup'}
                    </th>
                    <td>
                      <Metric value={w?.icmp.mean_rtt_ms} unit="ms" />
                    </td>
                    <td>
                      <Metric value={w?.icmp.loss_percent} unit="%" />
                    </td>
                    <td>
                      <Indicator value={w?.state} />
                    </td>
                  </tr>
                  <tr>
                    <td colSpan={4}>
                      <Protocols sample={w} />
                    </td>
                  </tr>
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}

export default function App() {
  const [page, setPage] = useState(currentPage)
  const { connection, data, refresh, busy, checked } = useStatus()
  useEffect(() => {
    function navigate() {
      setPage(currentPage())
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])
  useEffect(() => {
    document.title = page + ' · NetPilot'
  }, [page])
  const overview = page === 'Overview'
  const [lab, setLab] = useState(false)
  const overviewFeed = useEvents(data, 1440, '', overview ? 200 : 20, undefined, !overview)
  const notifications = useRouteNotices(data, overviewFeed.page?.items)
  const banner = <RouteNotice {...notifications} />
  const [presenting, present] = useState(false)
  const op = useOperator(data, page === 'Policy' || (overview && (lab || presenting)))
  function openLab() {
    setLab(!lab)
    if (!lab && window.matchMedia?.('(max-width:1229px)').matches)
      requestAnimationFrame(() => {
        const panel = document.getElementById('simulation')
        panel?.focus({ preventScroll: true })
        panel?.scrollIntoView({ block: 'start' })
      })
  }
  const notice =
    connection === 'Offline'
      ? 'Backend offline. Retrying automatically.'
      : connection === 'Error'
        ? 'Status request failed. Retrying automatically.'
        : connection === 'Reconnecting'
          ? 'Reconnecting to the backend…'
          : connection === 'Loading'
            ? 'Checking backend availability…'
            : null
  return (
    <>
      {(!presenting || !overview) && banner}
      <Header page={page} connection={connection} />
      <main className="wrap">
        <div className="heading">
          <h1>{overview ? 'Network overview' : page}</h1>
          <div className="actions">
            {checked && page !== 'Reports' && (
              <span>
                {data?.stale && data.observed_at ? (
                  <b className="stale">Stale observations</b>
                ) : (
                  <>Last update {checked.toLocaleTimeString([], { hour12: false })}</>
                )}
              </span>
            )}
            {overview && (
              <button
                className="lab-toggle"
                aria-expanded={lab}
                aria-controls="simulation"
                onClick={openLab}
              >
                <FlaskConical />
                Simulation Lab
              </button>
            )}
            <button className="refresh" aria-label="Refresh" onClick={refresh} disabled={busy}>
              <RefreshCw />
              Refresh
            </button>
          </div>
        </div>
        {notice && (
          <p role="status" className="notice">
            {notice}
          </p>
        )}
        {overview && (
          <div className={lab ? 'lab-workspace' : undefined}>
            <Topology
              data={data}
              op={op}
              feed={overviewFeed}
              banner={banner}
              present={present}
              presenting={presenting}
            />
            {lab && <Simulation op={op} />}
          </div>
        )}
        <div className={overview ? 'columns' : 'single'}>
          {(overview || page === 'Monitoring') && (
            <HistoryView
              key={page}
              data={data}
              overviewFeed={overview ? overviewFeed : undefined}
              overview={overview}
              table={<Performance data={data} overview={overview} />}
            />
          )}
          {page === 'Events' && <EventHistory data={data} />}
          {page === 'Policy' && <PolicyPage op={op} />}
          {page === 'Reports' && <Reports online={!!data} />}
        </div>
      </main>
    </>
  )
}
