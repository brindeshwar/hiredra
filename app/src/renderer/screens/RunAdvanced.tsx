// Run's Advanced part (decision #85): one step of the run at a time, and the jobs the checks held back, which can be
// brought in or rejected. Step buttons live only here, never in Settings.

import { useCallback, useEffect, useState } from 'react'
import type { Api, JobList, Run, Stage } from '../api'
import { Busy, ErrorLine, percent } from '../ui'

export const STEPS: [Stage, string][] = [
  ['find', 'Search the job sites'],
  ['filter', 'Filter'],
  ['extraction', 'Read the jobs'],
  ['sync', 'Learn new skill names'],
  ['describe', 'Describe new skills'],
  ['scoring', 'Score'],
  ['packets', 'Résumés and letters']
]
export const HELD: Record<string, string> = {
  suspect: 'may be spam',
  likely_ghost: 'may be an old or fake posting',
  low_confidence: 'the reading was unsure',
  few_skills: 'too few skills read'
}
const SIZE = 25
const PACKETS = 25

/** "1 h 4 min", "3 min", "under a minute". */
export function took(from: string, to: string): string {
  const minutes = Math.round((new Date(to).getTime() - new Date(from).getTime()) / 60000)
  if (minutes < 1) return 'under a minute'
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

/** What the row says about the step's latest run in this session of the app. */
export function lastLine(run: Run | undefined): string {
  if (!run) return 'Not run since the app started'
  const day = new Date(run.started_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
  if (run.state === 'running') return `Running since ${new Date(run.started_at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`
  if (run.state === 'failed') return `Last: ${day}, did not finish`
  return `Last: ${day}, ${took(run.started_at, run.finished_at ?? run.started_at)}`
}

export function Steps({ api }: { api: Api }) {
  const [runs, setRuns] = useState<Run[]>([])
  const load = useCallback(() => api.runs().then(setRuns).catch(() => {}), [api])
  useEffect(() => {
    void load()
  }, [load])
  const going = runs.some((r) => r.state === 'running')
  useEffect(() => {
    if (!going) return
    const t = setInterval(() => void load(), 3000)
    return () => clearInterval(t)
  }, [going, load])
  const latest = (stage: Stage) => runs.filter((r) => r.stage === stage).sort((a, b) => (a.started_at < b.started_at ? 1 : -1))[0]
  return (
    <div className="adv-part">
      <h3>Run one step</h3>
      {STEPS.map(([stage, label]) => {
        const run = latest(stage)
        return (
          <div key={stage} className="adv-row">
            <span>{label}</span>
            <span className="muted small">
              {lastLine(run)}
              {run?.state === 'failed' && run.log.length > 0 && <span className="error block">{run.log.filter((l) => l.trim()).at(-1)}</span>}
            </span>
            <Busy disabled={run?.state === 'running'} onClick={() => api.startRun(stage, stage === 'packets' ? PACKETS : undefined).then(load)}>
              {run?.state === 'running' ? 'Running' : 'Run this step'}
            </Busy>
          </div>
        )
      })}
    </div>
  )
}

export function Held({ api, shown, setShown }: { api: Api; shown: boolean; setShown: (b: boolean) => void }) {
  const [count, setCount] = useState<number | null>(null)
  useEffect(() => {
    api.jobs('review', 1).then((l) => setCount(l.total)).catch(() => {})
  }, [api, shown])
  return (
    <div className="adv-part">
      <h3>Held by the checks</h3>
      <div className="adv-row">
        <span>{count === null ? '' : `${count.toLocaleString('en-US')} jobs`}</span>
        <span className="muted small">Kept out of New and Earlier: may be spam, too few skills read, or the reading was unsure.</span>
        <button disabled={!count} onClick={() => setShown(!shown)}>{shown ? 'Hide' : 'Show them'}</button>
      </div>
    </div>
  )
}

export function HeldList({ api }: { api: Api }) {
  const [page, setPage] = useState(0)
  const [list, setList] = useState<JobList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(
    () => api.jobs('review', SIZE, page * SIZE).then(setList, (e: unknown) => setError(e instanceof Error ? e.message : String(e))),
    [api, page]
  )
  useEffect(() => {
    void load()
  }, [load])
  const pages = list ? Math.max(1, Math.ceil(list.total / SIZE)) : 1
  return (
    <div className="run-list">
      <ErrorLine error={error} />
      <ul className="jobs held">
        {list?.items.map((j) => (
          <li key={j.job_id}>
            <div className="job-name">
              <span className="job-title">{j.title ?? j.job_id}</span>
              <span className="muted small">{[j.company, j.location].filter(Boolean).join(' · ')}</span>
              <span className="need-line small">Held: {(j.review_reason ?? []).map((r) => HELD[r] ?? r).join(', ')}</span>
            </div>
            <span className="pct">{percent(j.score)}</span>
            <span className="buttons">
              <Busy onClick={() => api.release(j.job_id).then(load)}>Bring in</Busy>
              <Busy kind="danger" onClick={() => api.reject(j.job_id).then(load)}>Reject</Busy>
            </span>
          </li>
        ))}
      </ul>
      {pages > 1 && (
        <div className="pager">
          <button disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <span className="muted small">Page {page + 1} of {pages}</span>
          <button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      )}
    </div>
  )
}
