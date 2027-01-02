// Settings, Score numbers (pictures 44 and 45; decision #94): what the ratings set, the star lines in Auto or Manual,
// and the star levels whose jobs get a résumé by themselves. The weights are shown, never edited: only ratings set
// them. Every change is saved at once.

import { useEffect, useState } from 'react'
import type { Api, ScoreSave, ScoreView } from '../api'
import { ErrorLine, Stars } from '../ui'

const four = (x: number | null) => (x === null ? '-' : x.toFixed(4))

/** Where each of 2, 3, 4 and 5 stars starts; a line with no ratings beyond it takes its neighbour's. */
function startLines(v: ScoreView): number[] {
  const given = v.hand_lines.length === 4 ? v.hand_lines : v.learned_lines
  const out = [...given]
  for (let i = 0; i < 4; i++) if (out[i] === null) out[i] = out.slice(i).find((x) => x !== null) ?? out.slice(0, i).reverse().find((x) => x !== null) ?? 0
  return out as number[]
}

export function ScoreNumbers({ api }: { api: Api }) {
  const [view, setView] = useState<ScoreView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [lines, setLines] = useState<string[]>([])

  const show = (v: ScoreView) => {
    setView(v)
    setError(null)
    setLines(startLines(v).map(String)) // exact: a rounded line would move jobs between stars
  }
  useEffect(() => {
    api.score().then(show, (e: Error) => setError(e.message))
  }, [api])

  if (!view) return <ErrorLine error={error} />
  const save = (next: Partial<ScoreSave>) => {
    const body: ScoreSave = { mode: view.mode, resume_from: view.resume_from, ...next }
    // Lines typed but not saved stay out of a save of the ticks: the saved ones are sent.
    if (body.mode === 'manual' && !body.lines) body.lines = startLines(view)
    api.saveScore(body).then(show, (e: Error) => setError(`Not saved: ${e.message}`))
  }
  const manual = view.mode === 'manual'
  const learnedFrom = (n: number) => view.learned_lines[n - 2]
  const typed = (n: number) => lines[n - 2]
  const commit = () => {
    const xs = lines.map(Number)
    if (xs.some((x) => !Number.isFinite(x))) {
      setError('Type a number for each star level.')
      return
    }
    save({ mode: 'manual', lines: xs })
  }

  return (
    <div className="settings-page score-page">
      <h1>Score numbers</h1>
      <p className="muted">How your jobs are scored and sorted into stars.</p>
      <p className="note">
        {view.ratings === 0
          ? `No ratings yet. The starting numbers are used until you rate ${view.next_in} jobs.`
          : `Learned from ${view.ratings} ratings. The next update comes after ${view.next_in} more.`}
      </p>

      <div className="set-row">
        <div>
          <div>Star lines</div>
          <div className="muted small">
            {manual ? 'You can move the star lines. Switch to Auto to use the learned ones again.' : 'The star lines follow your ratings. Switch to Manual to move them.'}
          </div>
        </div>
        <div className="tabs">
          <button className={manual ? 'tab' : 'tab active'} aria-pressed={!manual} onClick={() => manual && save({ mode: 'auto', lines: undefined })}>
            Auto
          </button>
          <button className={manual ? 'tab active' : 'tab'} aria-pressed={manual} onClick={() => !manual && save({ mode: 'manual' })}>
            Manual
          </button>
        </div>
      </div>

      <h2>Stars</h2>
      <table className="stars-table">
        <thead>
          <tr>
            <th>Stars</th>
            <th>Score from</th>
            <th>Jobs today</th>
            <th>Résumé made</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {view.levels.map((l) => {
            const moved = manual && l.stars > 1 && learnedFrom(l.stars) !== null && Math.abs(Number(typed(l.stars)) - (learnedFrom(l.stars) as number)) > 5e-5
            return (
              <tr key={l.stars}>
                <td><Stars n={l.stars} /></td>
                <td>
                  {l.stars === 1 ? (
                    <strong>below {four(l.below)}</strong>
                  ) : manual ? (
                    <input
                      className="num"
                      inputMode="decimal"
                      aria-label={`Score ${l.stars} stars start at`}
                      value={typed(l.stars)}
                      onChange={(e) => setLines(lines.map((x, i) => (i === l.stars - 2 ? e.target.value : x)))}
                      onBlur={commit}
                      onKeyDown={(e) => e.key === 'Enter' && commit()}
                    />
                  ) : (
                    <strong>{four(l.from)}</strong>
                  )}
                </td>
                <td>{l.jobs.toLocaleString('en-IN')}</td>
                <td>
                  {l.stars > 1 && (
                    <input
                      type="checkbox"
                      aria-label={`Make résumés for ${l.stars}-star jobs`}
                      checked={l.resume}
                      disabled={l.stars === 5}
                      onChange={(e) => save({ resume_from: e.target.checked ? l.stars : l.stars + 1 })}
                    />
                  )}
                </td>
                <td className="muted small">
                  {l.stars === 1
                    ? 'not offered for applying'
                    : moved
                      ? <span className="from hand">changed by you</span>
                      : !l.rated ? `set once you give ${l.stars}-star ratings` : ''}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {manual && (
        <p className="note">
          Learned lines: {[5, 4, 3, 2].map((n) => `${n} stars from ${four(learnedFrom(n))}`).join(', ')}. Learning goes on while you are in Manual.
        </p>
      )}
      {view.resume_from < 4 && (
        <p className="note">Each star level you tick makes more résumés and uses more AI requests, so the daily limit runs out sooner.</p>
      )}
      <ErrorLine error={error} />

      <h2>Weights</h2>
      <p className="muted small">Set by your ratings. They can&apos;t be changed by hand.</p>
      <div className="weights-list">
        <div><span>Field weight</span><strong>{view.weights.field.toFixed(2)}</strong><span className="muted small">how much the field of the job counts</span></div>
        <div><span>Missing-skill weight</span><strong>{view.weights.missing_skill.toFixed(2)}</strong><span className="muted small">how much a skill you lack takes off</span></div>
        <div><span>A skill counts as covered from</span><strong>{view.weights.covered_from.toFixed(3)}</strong><span className="muted small">how close your skill must be</span></div>
        <div><span>Nice-to-have skills count</span><strong>{view.weights.nice_to_have.toFixed(2)}</strong><span className="muted small">of a must-have skill</span></div>
      </div>
    </div>
  )
}
