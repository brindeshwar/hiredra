// Re-score: shown on the Profile screen while job scores still use other skills than the profile's. One button starts the
// run; a skill that may be one the app already knows is asked about first.

import { useEffect, useState } from 'react'
import type { Api, Run } from '../api'
import { Busy, useLoad } from '../ui'

const ASKS = 3 // the run's exit code when it waits for answers: nothing went wrong

/** The step a run is at, in the words it prints: "STEP 2 of 4: ..." */
export function stepOf(log: string[]): string {
  return log.filter((l) => l.startsWith('STEP ')).at(-1)?.replace('STEP', 'Step') ?? 'Starting'
}

export function Rescore({ api, base }: { api: Api; base: string }) {
  const info = useLoad(() => api.rescoreNeeded(), [base])
  const [run, setRun] = useState<Run | null>(null)
  const [same, setSame] = useState<Record<string, boolean>>({})

  useEffect(() => {
    // The profile changed, or the screen was opened again: forget a finished run, pick up one still going.
    setSame({})
    setRun((r) => (r?.state === 'running' ? r : null))
    api.runs().then((all) => setRun((r) => r ?? all.find((x) => x.stage === 'rescore' && x.state === 'running') ?? null)).catch(() => {})
  }, [api, base])
  useEffect(() => {
    if (run?.state !== 'running') return
    const t = setTimeout(async () => {
      const next = await api.run(run.id).catch(() => ({ ...run })) // a new object, so that it asks again
      setRun(next)
      if (next.state !== 'running') info.reload()
    }, 1000)
    return () => clearTimeout(t)
  }, [run, api, info])

  const start = async () => setRun(await api.startRescore())
  const answer = async (token: string, yes: boolean) => {
    const all = { ...same, [token]: yes }
    setSame(all)
    if (!links.every((l) => l.token in all)) return
    await api.answerLinks(all)
    info.reload()
    await start()
  }

  if (run?.state === 'running') return <div className="note rescore" role="status">Re-scoring your jobs. {stepOf(run.log)}.</div>
  if (info.error) return <p className="muted small">Could not check whether your job scores are up to date. Is the database running?</p>
  if (!info.data) return null
  const { needed, jobs, links } = info.data
  if (!needed) return run?.state === 'ok' ? <div className="note said" role="status"><strong>✓ Every job score now uses your current skills.</strong></div> : null
  return (
    <div className="note rescore">
      {links.length > 0 ? (
        <>
          <strong>{links.length === 1 ? 'One question' : `${links.length} questions`} before the re-score</strong>
          {links.filter((l) => !(l.token in same)).map((l) => (
            <div key={l.token} className="profile-row">
              <span>Is your <code>{l.token}</code> the same skill as <code>{l.node}</code>, which the app already knows?</span>
              <span className="buttons">
                <Busy onClick={() => answer(l.token, true)}>The same</Busy>
                <Busy onClick={() => answer(l.token, false)}>Different</Busy>
              </span>
            </div>
          ))}
        </>
      ) : (
        <div className="profile-row">
          <span>
            <strong>Your skills changed.</strong>{' '}
            {jobs > 0 ? `${jobs.toLocaleString()} job score${jobs === 1 ? ' still uses' : 's still use'} the old ones.` : 'The app still matches jobs with the old ones.'} Re-scoring takes one to two minutes and uses no AI calls.
          </span>
          <Busy kind="primary" onClick={start}>Re-score now</Busy>
        </div>
      )}
      {run?.state === 'failed' && run.exit_code !== ASKS && (
        <>
          <p className="error">The re-score stopped. Your profile is fine; you can try again.</p>
          <pre className="log">{run.log.slice(-6).join('\n')}</pre>
        </>
      )}
    </div>
  )
}
