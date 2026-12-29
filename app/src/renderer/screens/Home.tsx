// Home (decisions #83, #85): the Run button and the summary, what needs you, and every application with the tabs
// Active, Waiting, Interviews and Closed. A click opens the application on the right.

import { useEffect, useMemo, useRef, useState } from 'react'
import type { AppItem, HomeTab, NeedKind, WholeRun } from '../api'
import { dayText, ErrorLine, useLoad } from '../ui'
import { ApplicationPanel } from './Application'
import { OpenedJob } from './OpenedJob'
import type { ScreenProps } from './index'

const TABS: [HomeTab, string][] = [['active', 'Active'], ['waiting', 'Waiting'], ['interviews', 'Interviews'], ['closed', 'Closed']]
export const STAGES: [AppItem['stage'], string][] = [
  ['waiting', 'Waiting'], ['replied', 'Replied'], ['interview', 'Interview'], ['offer', 'Offer'], ['hired', 'Hired'],
  ['rejected', 'Rejected'], ['no_answer', 'No answer'], ['withdrew', 'Withdrew'], ['skipped', 'Skipped']
]

/** The rows of one tab, kept to the chosen kinds and to one "Needs you" reason, by day either way. */
export function rows(items: AppItem[], tab: HomeTab, kinds: Set<string>, need: NeedKind | null, newest: boolean): AppItem[] {
  return items
    .filter((i) => i.tabs.includes(tab) && (kinds.size === 0 || kinds.has(i.stage)) && (!need || i.needs?.kind === need))
    .sort((a, b) => (a.day === b.day ? a.job_id.localeCompare(b.job_id) : a.day < b.day ? -1 : 1) * (newest ? -1 : 1))
}

const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : null

function RunButton({ api, go }: Pick<ScreenProps, 'api' | 'go'>) {
  const [run, setRun] = useState<WholeRun | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    api.wholeRun().then(setRun).catch(() => {})
  }, [api])
  const going = run?.state === 'running'
  return (
    <div className="run-big">
      <button
        className="primary"
        onClick={() => {
          if (going) return go('run')
          api.startWholeRun().then(() => go('run'), (e: unknown) => setError(e instanceof Error ? e.message : String(e)))
        }}
      >
        {going ? 'Show run' : 'Run'}
      </button>
      <ErrorLine error={error} />
    </div>
  )
}

function FilterButton({ kinds, setKinds, present }: { kinds: Set<string>; setKinds: (k: Set<string>) => void; present: Set<string> }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('mousedown', away)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', away)
      document.removeEventListener('keydown', esc)
    }
  }, [open])
  return (
    <div className="pop-wrap" ref={box}>
      <button aria-expanded={open} onClick={() => setOpen(!open)}>{kinds.size ? `Filter (${kinds.size})` : 'Filter'}</button>
      {open && (
        <div className="pop" role="dialog" aria-label="Show only">
          {STAGES.filter(([s]) => present.has(s)).map(([s, label]) => (
            <label key={s} className="check">
              <input
                type="checkbox"
                checked={kinds.has(s)}
                onChange={() => {
                  const next = new Set(kinds)
                  if (next.has(s)) next.delete(s)
                  else next.add(s)
                  setKinds(next)
                }}
              />
              {label}
            </label>
          ))}
          {kinds.size > 0 && <button className="link" onClick={() => setKinds(new Set())}>Clear</button>}
        </div>
      )}
    </div>
  )
}

export function HomeScreen({ api, go }: ScreenProps) {
  const home = useLoad(() => api.home(), [])
  const [tab, setTab] = useState<HomeTab>('active')
  const [kinds, setKinds] = useState<Set<string>>(new Set())
  const [need, setNeed] = useState<NeedKind | null>(null)
  const [newest, setNewest] = useState(true)
  const [open, setOpen] = useState<string | null>(null)
  const items = useMemo(() => home.data?.items ?? [], [home.data])
  const list = rows(items, tab, kinds, need, newest)
  const present = new Set(items.filter((i) => i.tabs.includes(tab)).map((i) => i.stage))
  const opened = items.find((i) => i.job_id === open)
  const h = home.data
  const s = h?.summary

  const showNeed = (kind: NeedKind) => {
    setNeed(kind)
    setTab('active')
    setKinds(new Set())
    const found = items.filter((i) => i.needs?.kind === kind)
    if (found.length === 1) setOpen(found[0].job_id)
  }

  const listPart = (
    <div>
      <div className="list-head">
        <div className="tabs" role="tablist">
          {TABS.map(([t, label]) => (
            <button key={t} role="tab" aria-selected={t === tab} className={t === tab ? 'tab active' : 'tab'}
              onClick={() => { setTab(t); setNeed(null) }}>
              {label} {items.filter((i) => i.tabs.includes(t)).length}
            </button>
          ))}
        </div>
        <div className="buttons">
          <button onClick={() => setNewest(!newest)}>{newest ? 'Newest first ↓' : 'Oldest first ↑'}</button>
          <FilterButton kinds={kinds} setKinds={setKinds} present={present} />
        </div>
      </div>
      {need && (
        <p className="refresh-note">
          Showing: {h?.needs.find((n) => n.kind === need)?.title ?? ''}.{' '}
          <button className="link" onClick={() => setNeed(null)}>Show all</button>
        </p>
      )}
      {h && items.length === 0 && (
        <p className="muted">No applications yet. Open a job on the Run page and mark it applied.</p>
      )}
      {h && items.length > 0 && list.length === 0 && <p className="muted">Nothing here.</p>}
      <ul className="apps">
        {list.map((i) => (
          <li key={i.job_id}>
            <button className={`app-row${i.needs ? ' asks' : ''}${i.job_id === open ? ' picked' : ''}`} onClick={() => setOpen(i.job_id)}>
              <span className="job-name">
                <span className="job-title">{i.title ?? i.job_id}</span>
                <span className="muted small">{[i.company, i.location].filter(Boolean).join(' · ')}</span>
                {i.needs && <span className="need-line small">{i.needs.line}</span>}
                {i.stage === 'skipped' && i.reason && <span className="muted small">{i.reason}</span>}
              </span>
              <span>{i.label}</span>
              <span className="muted right">{i.stage === 'skipped' ? 'skipped' : 'applied'} {dayText(i.day)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )

  return (
    <section className="home">
      <div className="home-top">
        <RunButton api={api} go={go} />
        <div className="summary">
          {s && (
            <>
              <span><b>{s.open}</b> open applications</span>
              <span><b>{s.waiting}</b> waiting</span>
              <span><b>{s.interviews}</b> interviews</span>
              <span><b>{s.offer}</b> offer</span>
              <span><b>{s.closed}</b> closed</span>
            </>
          )}
          <span className="muted small last-run">{h?.last_run ? `Last run ${when(h.last_run)}` : h ? 'No run yet' : ''}</span>
        </div>
      </div>
      <ErrorLine error={home.error} />
      {h && h.needs.length > 0 && (
        <div className="needs">
          <h2>Needs you</h2>
          {h.needs.map((n) => (
            <div key={n.kind} className="need">
              <span className="need-count">{n.count}</span>
              <span>{n.title} {n.hint && <span className="muted">{n.hint}</span>}</span>
              <button onClick={() => showNeed(n.kind)}>Show</button>
            </div>
          ))}
        </div>
      )}
      {open && opened ? (
        <div className="home-split">
          {listPart}
          {opened.stage === 'skipped' ? (
            <OpenedJob key={open} api={api} jobKey={open} onClose={() => setOpen(null)} onChanged={home.reload} />
          ) : (
            <ApplicationPanel key={open} api={api} jobKey={open} onClose={() => setOpen(null)} onChanged={home.reload} />
          )}
        </div>
      ) : (
        listPart
      )}
    </section>
  )
}
