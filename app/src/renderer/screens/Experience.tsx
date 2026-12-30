// Settings, Experience (picture 36; decisions #86, #91): one of five levels, and internships for students and first
// jobs. The lines under it say what the level drops; "Change any of it" opens every list, and a list changed there
// is kept as changed by hand until "Use what my level sets". Every change is saved at once.

import { useEffect, useState } from 'react'
import type { Api, ExperienceSave, ExperienceSets, ExperienceView, Level } from '../api'
import { ErrorLine } from '../ui'
import { Chips, SetRow } from './Roles'

const LEVELS: Record<Level, [string, string]> = {
  student: ['Student or intern', ''],
  '0-2': ['0–2 years', 'first jobs'],
  '2-5': ['2–5 years', ''],
  '5-8': ['5–8 years', 'senior'],
  '8+': ['8+ years', 'lead and above']
}
const NUMBERS: [number | null, string][] = [
  [2, 'II and up'],
  [3, 'III and up'],
  [4, 'IV and up'],
  [null, 'None']
]
const SHOWN = 8
const RESET = 'Use what my level sets'

/** The page's state as the service saves it: hand lists are the rows marked "hand". */
export function experienceBody(v: ExperienceView): ExperienceSave {
  const by_hand: ExperienceSave['by_hand'] = {}
  for (const key of Object.keys(v.sets) as (keyof ExperienceSets)[]) {
    if (v.sets[key].from === 'hand') by_hand[key] = v.sets[key].value
  }
  return { level: v.level, internships: v.internships, by_hand }
}

function quoted(items: string[], n: number): string {
  return items.slice(0, n).map((i) => `"${i}"`).join(', ')
}

function more(items: string[], n: number): string {
  return items.length > n ? ` and ${items.length - n} more` : ''
}

/** The lines that say what the lists drop, in the page's words. */
export function lines(s: ExperienceSets): string[] {
  const years = s.years.value
  const words = s.title_words.value
  const phrases = s.phrases.value
  const needed = s.phrases_needed.value
  const n = s.numbers_from.value
  return [
    years === null
      ? 'No job drops for the years it asks'
      : years === 0
        ? 'Jobs that ask for any years of experience drop out'
        : `Jobs asking for more than ${years} year${years === 1 ? '' : 's'} drop out`,
    words.length ? `Titles dropped: ${words.slice(0, SHOWN).join(', ')}${more(words, SHOWN)}` : 'No title drops for a level word',
    n === null
      ? 'No title drops for a level number'
      : n === 3
        ? '"Engineer III" and up drops; II is judged by the years asked'
        : `"Engineer ${n === 2 ? 'II' : 'IV'}" and up drops`,
    phrases.length
      ? `Jobs that say ${needed > 1 ? `${needed} or more of ` : ''}${quoted(phrases, 3)}${more(phrases, 3)} drop`
      : 'No job drops for what it says'
  ]
}

export function Experience({ api }: { api: Api }) {
  const [view, setView] = useState<ExperienceView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    api.experience().then(
      (v) => {
        setView(v)
        setOpen(Object.values(v.sets).some((s) => s.from === 'hand'))
      },
      (e: Error) => setError(e.message)
    )
  }, [api])

  const save = (next: ExperienceSave) => {
    setSaved(false)
    api.saveExperience(next).then(
      (v) => {
        setView(v)
        setError(null)
        setSaved(true)
      },
      (e: Error) => setError(`Experience not saved: ${e.message}`)
    )
  }
  const reset = (what: keyof ExperienceSets) =>
    api.resetExperience(what).then(setView, (e: Error) => setError(`Experience not saved: ${e.message}`))

  if (!view) return <ErrorLine error={error} />
  const b = experienceBody(view)
  const s = view.sets
  const hand = (key: keyof ExperienceSets, value: unknown) => save({ ...b, by_hand: { ...b.by_hand, [key]: value } })
  const row = (key: keyof ExperienceSets) => ({ from: s[key].from, onReset: () => reset(key), resetLabel: RESET })

  return (
    <div className="settings-page">
      <h1>Experience</h1>
      <p className="muted">How much experience you have. Jobs above it drop out.</p>
      <div className="levels" role="radiogroup" aria-label="Your experience">
        {view.levels.map((l) => (
          <button
            key={l}
            role="radio"
            aria-checked={l === view.level}
            className={l === view.level ? 'level picked' : 'level'}
            onClick={() => l !== view.level && save({ ...b, level: l })}
          >
            <span>{LEVELS[l][0]}</span>
            {LEVELS[l][1] && <span className="small">{LEVELS[l][1]}</span>}
          </button>
        ))}
      </div>
      {view.level === null && <p className="note">No level picked. The starting lists below are used until you pick one.</p>}
      {view.level !== null && view.internship_levels.includes(view.level) && (
        <label className="check internships">
          <input type="checkbox" checked={view.internships} onChange={(e) => save({ ...b, internships: e.target.checked })} />
          Include internships <span className="muted small">for students and first jobs</span>
        </label>
      )}

      <ul className="drops">
        {lines(s).map((l) => (
          <li key={l}>{l}</li>
        ))}
      </ul>

      <button className="disclose" aria-expanded={open} onClick={() => setOpen(!open)}>
        Change any of it <span className="muted small">for when a level is not quite you</span>
      </button>
      {open && (
        <div>
          <SetRow label="Most years a job may ask" note="Empty for no limit" {...row('years')}>
            <Years years={s.years.value} onSave={(y) => hand('years', y)} />
          </SetRow>
          <SetRow label="Title words dropped" {...row('title_words')}>
            <Chips items={s.title_words.value} onChange={(v) => hand('title_words', v)} />
          </SetRow>
          <SetRow label="Words dropped in the first line" note="The first line of the job text" {...row('opening_words')}>
            <Chips items={s.opening_words.value} onChange={(v) => hand('opening_words', v)} />
          </SetRow>
          <SetRow label="Level numbers dropped" note={'"Engineer III" or "Engineer 3"'} {...row('numbers_from')}>
            <select
              aria-label="Level numbers dropped"
              value={String(s.numbers_from.value)}
              onChange={(e) => hand('numbers_from', e.target.value === 'null' ? null : Number(e.target.value))}
            >
              {NUMBERS.map(([n, name]) => (
                <option key={String(n)} value={String(n)}>
                  {name}
                </option>
              ))}
            </select>
          </SetRow>
          <SetRow label="Senior phrases" {...row('phrases')}>
            <Chips items={s.phrases.value} limit={30} onChange={(v) => hand('phrases', v)} />
          </SetRow>
          <SetRow label="Phrases a job must say to drop" {...row('phrases_needed')}>
            <select
              aria-label="Phrases a job must say to drop"
              value={s.phrases_needed.value}
              onChange={(e) => hand('phrases_needed', Number(e.target.value))}
            >
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n} value={n}>
                  {n === 1 ? '1 is enough' : `${n} or more`}
                </option>
              ))}
            </select>
          </SetRow>
        </div>
      )}
      <ErrorLine error={error} />
      {saved && !error && <p className="muted small" role="status">Saved</p>}
    </div>
  )
}

function Years({ years, onSave }: { years: number | null; onSave: (y: number | null) => void }) {
  const shown = years === null ? '' : String(years)
  const [text, setText] = useState(shown)
  useEffect(() => setText(shown), [shown])
  const commit = () => {
    const t = text.trim()
    const y = t === '' ? null : Number(t)
    if (y === null || (Number.isInteger(y) && y >= 0 && y <= 40)) {
      if (y !== years) onSave(y)
    } else setText(shown)
  }
  return (
    <label className="days">
      <input
        className="num"
        type="number"
        min={0}
        max={40}
        value={text}
        aria-label="Most years a job may ask"
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => e.key === 'Enter' && commit()}
      />
      <span className="muted">years</span>
    </label>
  )
}
