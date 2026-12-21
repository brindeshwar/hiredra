// The run: one button for everything, and in plain words what it is doing, how long it still takes and what it found.

import { useEffect } from 'react'
import type { WholeRun } from '../api'
import { Busy, ErrorLine, fmtWhen, useLoad } from '../ui'
import type { ScreenProps } from './index'

const STEPS: Record<string, string> = {
  filter: 'Sorting out jobs that are not for you',
  extraction: 'Reading what the new jobs ask for',
  sync: 'Learning new skill names',
  describe: 'Learning new skill names',
  scoring: 'Scoring the new jobs',
  'new-packets': 'Making résumés and letters for the best jobs',
  audit: 'Last checks'
}
const PARTS: Record<string, string> = {
  find: 'The search',
  filter: 'Sorting jobs out',
  extraction: 'Reading jobs',
  sync: 'Learning skill names',
  describe: 'Learning skill names',
  scoring: 'Scoring',
  'new-packets': 'Résumés and letters',
  audit: 'Last checks',
  run: 'The run'
}

/** A guess is shown as one: to 5 minutes under an hour, to half hours above it. */
export function timeLeft(seconds: number): string {
  const minutes = seconds / 60
  if (minutes < 5) return 'a few minutes left'
  if (minutes < 55) return `about ${Math.ceil(minutes / 5) * 5} minutes left`
  const halves = Math.max(2, Math.round(minutes / 30))
  return halves === 2 ? 'about an hour left' : `about ${halves / 2} hours left`
}

const plural = (n: number, one: string) => `${n.toLocaleString('en-US')} ${one}${n === 1 ? '' : 's'}`

/** The lines of the box, the first in bold. */
export function runLines(run: WholeRun): string[] {
  const found = `${plural(run.good ?? 0, 'good new job')}, ${run.ready ?? 0} with résumé and letter ready`
  if (run.state === 'never') return ['Find new jobs', 'Searches, scores and makes résumés and letters. The first jobs come after about 30 minutes.']
  if (run.state === 'stopped') return [run.goes_on ? 'Stopped. Run goes on from here.' : 'Stopped. Run starts a new search.', found]
  if (run.state === 'done') return [`Finished ${fmtWhen(run.finished_at ?? null)}`, found]
  const step = run.step ? STEPS[run.step] ?? run.step : null
  if (!run.searching) return [step ?? 'Finishing', found]
  const left = run.seconds_left == null ? '' : `, ${timeLeft(run.seconds_left)}`
  const s = run.search
  const lines = [`Searching${left}`, found]
  if (s) lines.push(`${s.done.toLocaleString('en-US')} of ${plural(s.total, 'job page')} read. Now: ${s.reading.join(', ')}`)
  if (step) lines.push(`${step}, while the search goes on`)
  return lines
}

export function RunBox({ api }: Pick<ScreenProps, 'api'>) {
  const { data: run, error, reload } = useLoad(() => api.wholeRun(), [])
  useEffect(() => {
    const t = setInterval(reload, run?.state === 'running' ? 3000 : 15000)
    return () => clearInterval(t)
  }, [run?.state, reload])
  if (!run) return <ErrorLine error={error} />
  const [first, ...rest] = runLines(run)
  return (
    <div className="run-box">
      <div>
        <p className="run-now">{first}</p>
        {rest.map((line) => (
          <p key={line} className="muted">
            {line}
          </p>
        ))}
        {Object.entries(run.problems ?? {}).map(([stage, why]) => (
          <p key={stage} className="error">
            {PARTS[stage] ?? stage}: {why}
          </p>
        ))}
        <ErrorLine error={error} />
      </div>
      {run.state === 'running' ? (
        <Busy onClick={() => api.stopWholeRun().then(reload)}>Stop</Busy>
      ) : (
        <Busy kind="primary" onClick={() => api.startWholeRun().then(reload)}>
          Run
        </Busy>
      )}
    </div>
  )
}
