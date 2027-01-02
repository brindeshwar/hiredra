// The Run page (decisions #82, #83, #84): the run on top, then New and Earlier, 25 jobs a page. The list never moves by
// itself: green dots appear as packages finish, and one message says when most of the page would change.

import { useCallback, useEffect, useRef, useState } from 'react'
import type { Found, Run, RunJob, RunPage, Section } from '../api'
import { Busy, ErrorLine, percent, Stars } from '../ui'
import { OpenedJob } from './OpenedJob'
import { RunBox } from './RunBox'
import { Held, HeldList, Steps } from './RunAdvanced'
import type { ScreenProps } from './index'

const SIZE = 25
const FOUND: [Found, string][] = [['24h', '24 hours'], ['3d', '3 days'], ['7d', '7 days'], ['any', 'any time']]

export { percent } from '../ui'

/** How many of the jobs on the page are not on the fresh one; the message shows only when that is 70% or more. */
export function changed(shown: string[], fresh: string[]): number {
  const now = new Set(fresh)
  return shown.filter((k) => !now.has(k)).length
}
export const worthSaying = (shown: string[], fresh: string[]) =>
  shown.length > 0 && changed(shown, fresh) / shown.length >= 0.7

/** The jobs as shown, with their ready and waiting marks taken from the fresh page; their order stays. */
export function marks(shown: RunJob[], fresh: RunJob[]): RunJob[] {
  const byKey = new Map(fresh.map((j) => [j.job_id, j]))
  return shown.map((j) => {
    const f = byKey.get(j.job_id)
    return f ? { ...j, ready: f.ready, making: f.making } : j
  })
}

const where = (j: RunJob) => [j.company, j.location].filter(Boolean).join(' · ')
const seen = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })

export function checkLine(run: Run | null): string | null {
  if (!run) return null
  if (run.state === 'running') {
    // only the count: the log's other lines are for a person reading the log, not this page
    const at = [...run.log].reverse().find((l) => /^checked \d+ of \d+/.test(l))
    return at ? `Checking: ${at.slice(8)} done` : 'Checking…'
  }
  const last = run.log.find((l) => l.startsWith('CHECKED'))
  if (!last) return run.state === 'failed' ? 'The check did not finish.' : null
  const m = /CHECKED (\d+): (\d+) closed and taken off, (\d+) open, (\d+) could not/.exec(last)
  return m ? `Checked ${m[1]}: ${m[2]} closed and taken off, ${m[3]} still open, ${m[4]} could not be looked up.` : last
}

export function RunScreen({ api, arg }: ScreenProps) {
  const [section, setSection] = useState<Section>('new')
  const [found, setFound] = useState<Found>('any')
  const [number, setNumber] = useState(0)
  const [page, setPage] = useState<RunPage | null>(null)
  const [waiting, setWaiting] = useState<RunPage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(arg ?? null)
  const [check, setCheck] = useState<Run | null>(null)
  const [advanced, setAdvanced] = useState(false)
  const [held, setHeld] = useState(false)
  const shownRef = useRef<RunPage | null>(null)
  shownRef.current = page

  const load = useCallback(
    (show: boolean) =>
      api.runJobs(section, number, found).then(
        (fresh) => {
          setError(null)
          const shown = shownRef.current
          const keys = (p: RunPage) => p.items.map((j) => j.job_id)
          if (show || !shown || shown.items.length === 0) {
            setPage(fresh)
            setWaiting(null)
          } else if (worthSaying(keys(shown), keys(fresh))) {
            setPage({ ...shown, items: marks(shown.items, fresh.items), making: fresh.making, problem: fresh.problem })
            setWaiting(fresh)
          } else {
            setPage({ ...shown, items: marks(shown.items, fresh.items), making: fresh.making, problem: fresh.problem })
          }
        },
        (e: unknown) => setError(e instanceof Error ? e.message : String(e))
      ),
    [api, section, number, found]
  )

  useEffect(() => {
    void load(true)
    const t = setInterval(() => void load(false), 15000)
    return () => clearInterval(t)
  }, [load])

  useEffect(() => {
    api.lastCheck().then(setCheck).catch(() => {})
  }, [api])
  useEffect(() => {
    if (check?.state !== 'running') return
    const t = setTimeout(() => {
      api.run(check.id).then((r) => {
        setCheck(r)
        if (r.state !== 'running') void load(true)
      }).catch(() => {})
    }, 2000)
    return () => clearTimeout(t)
  }, [api, check, load])

  const pick = (s: Section) => {
    setSection(s)
    setNumber(0)
    setPage(null)
  }
  const pages = page ? Math.max(1, Math.ceil(page.total / SIZE)) : 1
  const fresh = waiting && page ? changed(page.items.map((j) => j.job_id), waiting.items.map((j) => j.job_id)) : 0

  const list = (
    <div className="run-list">
      <div className="list-head">
        <div className="tabs" role="tablist">
          <button role="tab" className={section === 'new' ? 'tab active' : 'tab'} onClick={() => pick('new')}>New</button>
          <button role="tab" className={section === 'earlier' ? 'tab active' : 'tab'} onClick={() => pick('earlier')}>Earlier</button>
        </div>
        {section === 'earlier' && (
          <label className="found">
            Found in{' '}
            <select value={found} onChange={(e) => { setFound(e.target.value as Found); setNumber(0) }}>
              {FOUND.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select>
          </label>
        )}
      </div>
      {section === 'earlier' && (
        <div className="check-line">
          <Busy disabled={check?.state === 'running'} onClick={() => api.checkOpen().then(setCheck)}>Check if still open</Busy>
          <span className="muted small">{checkLine(check) ?? 'Looks each job up on its company board. Indeed and LinkedIn jobs cannot be looked up.'}</span>
        </div>
      )}
      {waiting && (
        <p className="refresh-note">
          {fresh} of the {page?.items.length} have changed.{' '}
          <button className="link" onClick={() => { setPage(waiting); setWaiting(null) }}>Refresh</button>
        </p>
      )}
      <ErrorLine error={error} />
      {page?.problem && <p className="error">Résumés and letters could not be made: {page.problem}</p>}
      {page && page.items.length === 0 && (
        <p className="muted">{section === 'new' ? 'No new jobs yet. They come in while the run goes.' : 'Nothing here.'}</p>
      )}
      <ul className="jobs">
        {page?.items.map((j) => (
          <li key={j.job_id} className={j.job_id === open ? 'picked' : ''}>
            <div className="job-name">
              <span className="job-title">{j.title ?? j.job_id}</span>
              <span className="muted small">
                {where(j)}
                {section === 'earlier' && !j.checkable ? ` · not checked, last seen ${seen(j.last_seen_at)}` : ''}
              </span>
            </div>
            <span><Stars n={j.stars} /></span>
            <span className="pct">{percent(j.score)}</span>
            <span className={j.ready ? 'dot ready' : 'dot'} title={j.ready ? 'Résumé and letter ready' : undefined} />
            <button className="show" onClick={() => setOpen(j.job_id)} aria-busy={j.making || undefined}>
              {j.making ? <span className="spinner" aria-label="Making its résumé and letter" /> : 'Show'}
            </button>
          </li>
        ))}
      </ul>
      {pages > 1 && (
        <div className="pager">
          <button disabled={number === 0} onClick={() => setNumber(number - 1)}>Previous</button>
          <span className="muted small">Page {number + 1} of {pages}</span>
          <button disabled={number + 1 >= pages} onClick={() => setNumber(number + 1)}>Next</button>
        </div>
      )}
    </div>
  )

  return (
    <section className="run-page">
      <RunBox api={api} />
      <button className="link adv-toggle" aria-expanded={advanced} onClick={() => { setAdvanced(!advanced); setHeld(false) }}>
        Advanced {advanced ? '▴' : '▾'}
      </button>
      {advanced && (
        <div className="advanced">
          <Steps api={api} />
          <Held api={api} shown={held} setShown={setHeld} />
        </div>
      )}
      {held ? <HeldList api={api} /> : open ? (
        <div className="run-split">
          {list}
          <OpenedJob key={open} api={api} jobKey={open} onClose={() => setOpen(null)} onChanged={() => void load(true)} />
        </div>
      ) : (
        list
      )}
    </section>
  )
}
