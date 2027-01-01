// Settings, Résumé (pictures 38a and 38b; decisions #86, #93): the limits the résumé obeys, the approved lines as
// they print (View, with the Profile editor beside them), and the words every résumé and cover letter avoids.
// Overstated seniority and fields the user does not work in are never used; the other kinds are flagged.

import { useEffect, useRef, useState } from 'react'
import type { Api, AvoidGroup, AvoidKind, LibraryWord, Profile, ResumeLimits, ResumeSave, ResumeView } from '../api'
import { ErrorLine } from '../ui'
import { Editor, type Open } from './Profile'

const SHOWN = 5 // chips shown before "and N more"
const LINE_TYPES = ['job', 'project', 'research']

/** The page's state as the service saves it. */
export function resumeBody(v: ResumeView): ResumeSave {
  const avoid = Object.fromEntries(v.groups.map((g) => [g.kind, g.ticked])) as Record<AvoidKind, boolean>
  return {
    projects: v.projects,
    resumes_per_run: v.resumes_per_run,
    days: v.days,
    avoid,
    removed: v.removed,
    added: v.added,
    own: v.own,
    added_fields: v.added_fields
  }
}

/** The line under a kind's tick: a few of its words, and the answer that sets it. */
export function cardNote(g: AvoidGroup): string {
  const words = g.examples.join(', ')
  const by = g.set_by === 'experience' ? 'Set by your experience.' : g.set_by === 'roles' ? 'Set by your roles.' : ''
  return [words, by].filter(Boolean).join('. ')
}

const same = (a: string, b: string) => a.toLocaleLowerCase() === b.toLocaleLowerCase()

/** The body after a word is picked from the library: back on its kind, or added with its kind's force. */
export function withWord(b: ResumeSave, word: string, kind: string): ResumeSave {
  if (b.removed.some((w) => same(w, word))) return { ...b, removed: b.removed.filter((w) => !same(w, word)) }
  if (b.avoid[kind as AvoidKind] || b.added.some((w) => same(w, word))) return b
  return { ...b, added: [...b.added, word] }
}

/** The body after a field is added: back from the removed ones, or one of the user's own fields. */
export function withField(b: ResumeSave, word: string, inUse: string[]): ResumeSave {
  if (b.removed.some((w) => same(w, word))) return { ...b, removed: b.removed.filter((w) => !same(w, word)) }
  if (inUse.some((w) => same(w, word))) return b
  return { ...b, added_fields: [...b.added_fields, word] }
}

/** The body after a word's chip is removed. */
export function withoutWord(b: ResumeSave, word: string, kind: AvoidKind | 'own'): ResumeSave {
  if (kind === 'own') return { ...b, own: b.own.filter((w) => !same(w, word)) }
  if (b.added_fields.some((w) => same(w, word))) return { ...b, added_fields: b.added_fields.filter((w) => !same(w, word)) }
  if (b.added.some((w) => same(w, word))) return { ...b, added: b.added.filter((w) => !same(w, word)) }
  return { ...b, removed: [...b.removed, word] }
}

export function Resume({ api }: { api: Api }) {
  const [view, setView] = useState<ResumeView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [viewing, setViewing] = useState(false)

  useEffect(() => {
    api.resume().then(setView, (e: Error) => setError(e.message))
  }, [api])

  if (!view) return <ErrorLine error={error} />
  const b = resumeBody(view)
  const save = (next: ResumeSave) => {
    setSaved(false)
    api.saveResume(next).then(
      (v) => {
        setView(v)
        setError(null)
        setSaved(true)
      },
      (e: Error) => setError(`Résumé settings not saved: ${e.message}`)
    )
  }
  const limit = (key: keyof ResumeLimits, value: number) => save({ ...b, [key]: value })
  const searchFields = (q: string) => api.searchRoles(q).then((rs) => rs.map((r) => ({ name: r.name, kind: 'role' })))

  return (
    <div className="settings-page">
      <h1>Résumé</h1>
      <p className="muted">Limits and wording rules for every résumé and cover letter.</p>

      <NumberRow label="Projects" note="At most. Picked for each job." value={view.projects} range={view.limits.projects} onSave={(n) => limit('projects', n)} />
      <NumberRow
        label="Résumés per run"
        note="For the best new jobs. After that, 5 ahead of the job you open."
        value={view.resumes_per_run}
        range={view.limits.resumes_per_run}
        onSave={(n) => limit('resumes_per_run', n)}
      />
      <NumberRow label="Indeed and LinkedIn jobs" note="Only if seen within this time" unit="days" value={view.days} range={view.limits.days} onSave={(n) => limit('days', n)} />
      <div className="set-row">
        <div>
          <div>Résumé lines</div>
          <div className="muted small">Your approved lines, as they print</div>
        </div>
        <div>
          <button onClick={() => setViewing(true)}>View lines</button>
        </div>
      </div>

      <h2 className="avoid-head">What should your résumé avoid?</h2>
      <p className="muted">Choose the kinds of wording to keep out. Each fills in its words, which you can change.</p>
      <div className="avoid-cards">
        {view.groups.map((g) => (
          <label key={g.kind} className={g.ticked ? 'avoid-card on' : 'avoid-card'}>
            <input type="checkbox" checked={g.ticked} onChange={() => save({ ...b, avoid: { ...b.avoid, [g.kind]: !g.ticked } })} />
            <span>
              <strong>{g.name}</strong>
              <span className="muted small">{cardNote(g)}</span>
            </span>
          </label>
        ))}
      </div>
      <p className="muted small">Seniority and field words are never used. Other words are flagged for you to change.</p>

      {view.groups
        .filter((g) => g.ticked || g.words.length > 0)
        .map((g) => (
          <div key={g.kind} className="set-row words-row">
            <div>{g.name}</div>
            {g.kind === 'fields' ? (
              <Words
                api={api}
                words={g.words}
                name={g.name}
                search={searchFields}
                ownLabel="as a field"
                onRemove={(w) => save(withoutWord(b, w, g.kind))}
                onPick={(w) => save(withField(b, w, g.words))}
                onOwn={(w) => save(withField(b, w, g.words))}
              />
            ) : (
              <Words
                api={api}
                words={g.words}
                name={g.name}
                onRemove={(w) => save(withoutWord(b, w, g.kind))}
                onPick={(w, kind) => save(withWord(b, w, kind))}
                onOwn={(w) => save({ ...b, own: [...b.own, w] })}
              />
            )}
          </div>
        ))}
      <div className="set-row words-row">
        <div>Your own words</div>
        <Words
          api={api}
          words={view.own}
          name="Your own words"
          onRemove={(w) => save(withoutWord(b, w, 'own'))}
          onPick={(w, kind) => save(withWord(b, w, kind))}
          onOwn={(w) => save({ ...b, own: [...b.own, w] })}
        />
      </div>

      {!view.given && <p className="muted small">Not saved yet. Until you change something here, résumés use the built-in checks.</p>}
      <ErrorLine error={error} />
      {saved && !error && <p className="muted small" role="status">Saved</p>}
      {viewing && <LinesPanel api={api} projects={view.projects} onClose={() => setViewing(false)} />}
    </div>
  )
}

function NumberRow({ label, note, value, range, unit, onSave }: {
  label: string
  note: string
  value: number
  range: [number, number]
  unit?: string
  onSave: (n: number) => void
}) {
  const [text, setText] = useState(String(value))
  useEffect(() => setText(String(value)), [value])
  const n = Number(text)
  const ok = Number.isInteger(n) && n >= range[0] && n <= range[1]
  const commit = () => {
    if (ok && n !== value) onSave(n)
    else if (!ok) setText(String(value))
  }
  return (
    <div className="set-row">
      <div>
        <div>{label}</div>
        <div className="muted small">{note}</div>
      </div>
      <div>
        <span className="number-box">
          <input
            type="number"
            aria-label={label}
            min={range[0]}
            max={range[1]}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => e.key === 'Enter' && commit()}
          />
          {unit && <span className="muted">{unit}</span>}
        </span>
        {!ok && text !== '' && <p className="muted small">A whole number from {range[0]} to {range[1]}</p>}
      </div>
    </div>
  )
}

function Words({ api, words, name, search, ownLabel = 'as your own word', onRemove, onPick, onOwn }: {
  api: Api
  words: string[]
  name: string
  /** Where the Add box looks: the library's wording, unless given (the Fields row looks in the roles). */
  search?: (q: string) => Promise<LibraryWord[]>
  ownLabel?: string
  onRemove: (word: string) => void
  onPick?: (word: string, kind: string) => void
  onOwn?: (word: string) => void
}) {
  const [all, setAll] = useState(false)
  const [adding, setAdding] = useState(false)
  const [text, setText] = useState('')
  const [found, setFound] = useState<LibraryWord[]>([])
  const [at, setAt] = useState(0)
  const asked = useRef(0)

  useEffect(() => {
    const q = text.trim()
    if (!q) {
      setFound([])
      return
    }
    const n = ++asked.current
    ;(search ?? api.searchWords)(q).then((r) => n === asked.current && (setFound(r), setAt(0)), () => setFound([]))
  }, [api, text])

  const close = () => {
    setText('')
    setFound([])
    setAdding(false)
  }
  const typed = text.trim()
  const ownOffer = onOwn && typed && !found.some((f) => same(f.name, typed))
  const options = found.length + (ownOffer ? 1 : 0)
  const choose = (i: number) => {
    if (i < found.length) onPick?.(found[i].name, found[i].kind)
    else if (ownOffer) onOwn?.(typed)
    close()
  }
  const shown = all ? words : words.slice(0, SHOWN)
  return (
    <ul className="chips">
      {shown.map((w) => (
        <li key={w} className="chip">
          {w}
          <button className="chip-x" aria-label={`Remove ${w} from ${name}`} onClick={() => onRemove(w)}>
            ×
          </button>
        </li>
      ))}
      {words.length > SHOWN && (
        <li>
          <button className="link-button muted" onClick={() => setAll(!all)}>
            {all ? 'Show fewer' : `and ${words.length - SHOWN} more`}
          </button>
        </li>
      )}
      {onPick && (
        <li className="place-add">
          {adding ? (
            <>
              <input
                className="chip-input"
                autoFocus
                value={text}
                placeholder="Type a word"
                aria-label={`Add a word to ${name}`}
                role="combobox"
                aria-expanded={options > 0}
                autoComplete="off"
                onChange={(e) => setText(e.target.value)}
                onBlur={() => setTimeout(close, 150)}
                onKeyDown={(e) => {
                  if (e.key === 'ArrowDown') setAt((i) => Math.min(i + 1, options - 1))
                  else if (e.key === 'ArrowUp') setAt((i) => Math.max(i - 1, 0))
                  else if (e.key === 'Enter' && options > 0) choose(at)
                  else if (e.key === 'Escape') close()
                  else return
                  e.preventDefault()
                }}
              />
              {options > 0 && (
                <ul className="role-results" role="listbox">
                  {found.map((f, i) => (
                    <li key={f.name} role="option" aria-selected={i === at}>
                      <button className={i === at ? 'picked' : ''} onMouseEnter={() => setAt(i)} onMouseDown={(e) => e.preventDefault()} onClick={() => choose(i)}>
                        <span>{f.name}</span>
                        <span className="muted small">{KIND_LABEL[f.kind] ?? f.kind}</span>
                      </button>
                    </li>
                  ))}
                  {ownOffer && (
                    <li role="option" aria-selected={at === found.length}>
                      <button
                        className={at === found.length ? 'picked' : ''}
                        onMouseEnter={() => setAt(found.length)}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => choose(found.length)}
                      >
                        <span>
                          Add "{typed}" {ownLabel}
                        </span>
                      </button>
                    </li>
                  )}
                </ul>
              )}
            </>
          ) : (
            <button className="chip add" onClick={() => setAdding(true)}>
              + Add
            </button>
          )}
        </li>
      )}
    </ul>
  )
}

const KIND_LABEL: Record<string, string> = {
  vague: 'Vague duties',
  buzzword: 'Buzzwords',
  self_praise: 'Self-praise',
  seniority: 'Overstated seniority',
  filler: 'Filler',
  role: 'Role'
}

/** The approved lines as they print, beside the page; Edit opens the Profile editor here. */
function LinesPanel({ api, projects, onClose }: { api: Api; projects: number; onClose: () => void }) {
  const [profile, setProfile] = useState<Profile | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState<Open | null>(null)
  const [said, setSaid] = useState<string | null>(null)
  const load = () => api.profile().then(setProfile, (e: Error) => setError(e.message))
  useEffect(() => {
    void load()
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [api])

  const sections = (profile?.sections ?? []).filter((s) => s.entries.some((e) => LINE_TYPES.includes(e.type)))
  return (
    <aside className="lines-panel" role="dialog" aria-label="Résumé lines">
      <div className="lines-head">
        <h2>Résumé lines</h2>
        <button onClick={onClose}>Close</button>
      </div>
      {profile && open ? (
        <Editor
          api={api}
          base={profile.hash}
          open={open}
          onBack={() => setOpen(null)}
          onSaved={(message) => {
            setSaid(message)
            setOpen(null)
            void load()
          }}
        />
      ) : (
        <>
          <p className="muted small">Every job line prints. For each job, up to {projects} projects and their best lines are picked.</p>
          {said && <p className="note said" role="status">✓ {said}</p>}
          <ErrorLine error={error} />
          {sections.map((s) => (
            <div key={s.section} className="lines-section">
              <h3>{s.section}</h3>
              {s.entries
                .filter((e) => LINE_TYPES.includes(e.type))
                .map((e) => (
                  <div key={e.name} className="lines-entry">
                    <div className="profile-row">
                      <strong>{e.name}</strong>
                      <button aria-label={`Edit ${e.name}`} onClick={() => setOpen({ section: s.section, name: e.name, text: e.text })}>
                        Edit
                      </button>
                    </div>
                    {e.printed.length > 0 ? (
                      <ul>
                        {e.printed.map((l) => (
                          <li key={l}>{l}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted small">No approved lines yet.</p>
                    )}
                  </div>
                ))}
            </div>
          ))}
        </>
      )}
    </aside>
  )
}
