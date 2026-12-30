// Settings, Roles (pictures 34a, 34b, 35; decisions #86, #90): pick roles from the library; the related ones are
// ticked under them, and "What your roles set" shows every list the run uses. A list changed here is kept as
// changed by hand until "Use what my roles set". Every change is saved at once.

import { useEffect, useRef, useState } from 'react'
import type { Api, FieldKey, LibraryRole, RolesSave, RolesView, SetFrom, Sets, Site, TitleLists } from '../api'
import { ErrorLine } from '../ui'

const WEIGHTS: [number, string][] = [
  [1, 'Fully'],
  [0.5, 'Half'],
  [0.25, 'A little'],
  [0, 'Not at all']
]
const RELATED_SHOWN = 12
const TITLE_ROWS: [keyof TitleLists, string][] = [
  ['keep', 'A title must have one of'],
  ['drop', 'Dropped when the title has'],
  ['off_field', 'Other fields dropped'],
  ['off_field_unless', 'Unless the title also has']
]

function weightName(w: number): string {
  return WEIGHTS.find(([v]) => v === w)?.[1] ?? String(w)
}

/** The page's state as the service saves it: hand lists are the rows marked "hand". */
export function body(v: RolesView): RolesSave {
  const by_hand: RolesSave['by_hand'] = {}
  for (const key of Object.keys(v.sets) as (keyof Sets)[]) {
    if (v.sets[key].from === 'hand') by_hand[key] = v.sets[key].value
  }
  return {
    picked: v.picked.map((p) => p.name),
    also: v.related.filter((r) => r.ticked).map((r) => r.name),
    posted: v.posted,
    by_hand
  }
}

export function Roles({ api }: { api: Api }) {
  const [view, setView] = useState<RolesView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    api.roles().then(setView, (e: Error) => setError(e.message))
  }, [api])

  const save = (next: RolesSave) => {
    setSaved(false)
    api.saveRoles(next).then(
      (v) => {
        setView(v)
        setError(null)
        setSaved(true)
      },
      (e: Error) => setError(`Roles not saved: ${e.message}`)
    )
  }
  const reset = (what: keyof Sets) =>
    api.resetRoles(what).then(setView, (e: Error) => setError(`Roles not saved: ${e.message}`))

  if (!view) return <ErrorLine error={error} />
  const b = body(view)
  const hand = (key: keyof Sets, value: unknown) => save({ ...b, by_hand: { ...b.by_hand, [key]: value } })

  return (
    <div className="settings-page">
      <h1>Roles</h1>
      <p className="muted">Pick the jobs you want. The rest is worked out from your roles.</p>
      <RoleSearch api={api} onPick={(name) => !b.picked.includes(name) && save({ ...b, picked: [...b.picked, name] })} />
      {view.picked.length === 0 ? (
        <p className="note">No roles picked. The starting lists below are used until you add one.</p>
      ) : (
        <ul className="chips" aria-label="Your roles">
          {view.picked.map((p) => (
            <li key={p.name} className="chip strong">
              {p.name}
              <button
                className="chip-x"
                aria-label={`Remove ${p.name}`}
                onClick={() => save({ ...b, picked: b.picked.filter((n) => n !== p.name) })}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}

      {view.related.length > 0 && (
        <Related
          view={view}
          onTick={(name, on) => save({ ...b, also: on ? [...b.also, name] : b.also.filter((n) => n !== name) })}
        />
      )}

      <div className="posted">
        <span>Posted within</span>
        {(['indeed', 'linkedin'] as Site[]).map((site) => (
          <Days key={site} site={site} days={view.posted[site]} onSave={(d) => save({ ...b, posted: { ...b.posted, [site]: d } })} />
        ))}
      </div>

      <h2 className="sets-head">What your roles set</h2>
      <p className="muted small">Change any list here. A changed list stays until you reset it.</p>
      <SetRow label="Searched on Indeed" note={`Up to ${view.caps.indeed} searches`} from={view.sets.indeed.from} onReset={() => reset('indeed')}>
        <Chips items={view.sets.indeed.value} onChange={(v) => hand('indeed', v)} />
      </SetRow>
      <SetRow label="Searched on LinkedIn" note={`Up to ${view.caps.linkedin} searches`} from={view.sets.linkedin.from} onReset={() => reset('linkedin')}>
        <Chips items={view.sets.linkedin.value} onChange={(v) => hand('linkedin', v)} />
      </SetRow>
      {view.sets.titles.value === null ? (
        <SetRow label="Titles kept" from="roles">
          <p>A title that is one of your roles, or names one.</p>
        </SetRow>
      ) : (
        TITLE_ROWS.map(([key, label]) => {
          const lists = view.sets.titles.value as TitleLists
          return (
            <SetRow key={key} label={label} from={view.sets.titles.from} onReset={key === 'keep' ? () => reset('titles') : undefined}>
              <Chips items={lists[key]} onChange={(v) => hand('titles', { ...lists, [key]: v })} />
            </SetRow>
          )
        })
      )}
      <SetRow label="How much each field counts" from={view.sets.fields.from} onReset={() => reset('fields')}>
        <div className="field-weights">
          {(Object.keys(view.fields) as FieldKey[]).map((f) => (
            <label key={f}>
              <span>{view.fields[f]}</span>
              <select
                value={view.sets.fields.value[f]}
                onChange={(e) => hand('fields', { ...view.sets.fields.value, [f]: Number(e.target.value) })}
              >
                {WEIGHTS.some(([w]) => w === view.sets.fields.value[f]) ? null : (
                  <option value={view.sets.fields.value[f]}>{weightName(view.sets.fields.value[f])}</option>
                )}
                {WEIGHTS.map(([w, name]) => (
                  <option key={w} value={w}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      </SetRow>
      <ErrorLine error={error} />
      {saved && !error && <p className="muted small" role="status">Saved</p>}
    </div>
  )
}

function RoleSearch({ api, onPick }: { api: Api; onPick: (name: string) => void }) {
  const [text, setText] = useState('')
  const [found, setFound] = useState<LibraryRole[]>([])
  const [at, setAt] = useState(0)
  const asked = useRef(0)

  useEffect(() => {
    const q = text.trim()
    if (!q) {
      setFound([])
      return
    }
    const n = ++asked.current
    api.searchRoles(q).then((r) => n === asked.current && (setFound(r), setAt(0)), () => setFound([]))
  }, [api, text])

  const pick = (name: string) => {
    onPick(name)
    setText('')
    setFound([])
  }
  return (
    <div className="role-search">
      <label className="small" htmlFor="role-search">Add a role</label>
      <input
        id="role-search"
        value={text}
        placeholder="Type a role"
        autoComplete="off"
        role="combobox"
        aria-expanded={found.length > 0}
        aria-controls="role-results"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') setAt((i) => Math.min(i + 1, found.length - 1))
          else if (e.key === 'ArrowUp') setAt((i) => Math.max(i - 1, 0))
          else if (e.key === 'Enter' && found[at]) pick(found[at].name)
          else if (e.key === 'Escape') setFound([])
          else return
          e.preventDefault()
        }}
      />
      {found.length > 0 && (
        <ul className="role-results" id="role-results" role="listbox">
          {found.map((r, i) => (
            <li key={r.name} role="option" aria-selected={i === at}>
              <button className={i === at ? 'picked' : ''} onMouseEnter={() => setAt(i)} onClick={() => pick(r.name)}>
                <span>{r.name}</span>
                <span className="muted small">{FIELD_LABEL[r.field] ?? r.field}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {text.trim() && found.length === 0 && <p className="muted small">No role by that name in the library.</p>}
    </div>
  )
}

const FIELD_LABEL: Record<string, string> = {
  agent_llm: 'AI agents and LLMs',
  backend: 'Backend',
  data: 'Data',
  ml: 'Machine learning',
  generic_swe: 'Software in general',
  other: 'Other'
}

function Related({ view, onTick }: { view: RolesView; onTick: (name: string, on: boolean) => void }) {
  const [all, setAll] = useState(false)
  const shown = all ? view.related : view.related.slice(0, RELATED_SHOWN)
  const more = view.related.length - RELATED_SHOWN
  return (
    <section className="related">
      <h2>Related roles</h2>
      <p className="muted small">Searched and kept too. Untick any you don&apos;t want.</p>
      <div className="related-grid">
        {shown.map((r) => (
          <label key={r.name} className="check">
            <input type="checkbox" checked={r.ticked} onChange={(e) => onTick(r.name, e.target.checked)} />
            {r.name}
          </label>
        ))}
      </div>
      {more > 0 && (
        <button className="link" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show ${more} more`}
        </button>
      )}
    </section>
  )
}

function Days({ site, days, onSave }: { site: Site; days: number; onSave: (d: number) => void }) {
  const [text, setText] = useState(String(days))
  useEffect(() => setText(String(days)), [days])
  const name = site === 'indeed' ? 'Indeed' : 'LinkedIn'
  const commit = () => {
    const d = Number(text)
    if (Number.isInteger(d) && d >= 1 && d <= 60 && d !== days) onSave(d)
    else setText(String(days))
  }
  return (
    <label className="days">
      <input
        className="num"
        type="number"
        min={1}
        max={60}
        value={text}
        aria-label={`Days on ${name}`}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => e.key === 'Enter' && commit()}
      />
      <span className="muted">days on {name}</span>
    </label>
  )
}

const FROM: Record<SetFrom, string> = {
  roles: 'From your roles',
  level: 'From your level',
  hand: 'Changed by hand',
  start: 'Starting list'
}

export function SetRow({ label, note, from, onReset, resetLabel = 'Use what my roles set', children }: {
  label: string
  note?: string
  from: SetFrom
  onReset?: () => void
  resetLabel?: string
  children: React.ReactNode
}) {
  return (
    <div className="set-row">
      <div>
        <div>{label}</div>
        {note && <div className="muted small">{note}</div>}
        <div className={from === 'hand' ? 'from hand small' : 'from muted small'}>{FROM[from]}</div>
        {from === 'hand' && onReset && (
          <button className="link small" onClick={onReset}>
            {resetLabel}
          </button>
        )}
      </div>
      <div>{children}</div>
    </div>
  )
}

export function Chips({ items, onChange, limit }: { items: string[]; onChange: (items: string[]) => void; limit?: number }) {
  const [adding, setAdding] = useState(false)
  const [text, setText] = useState('')
  const [all, setAll] = useState(false)
  const shown = limit && !all ? items.slice(0, limit) : items
  const add = () => {
    const t = text.trim()
    if (t && !items.some((i) => i.toLowerCase() === t.toLowerCase())) onChange([...items, t])
    setText('')
    setAdding(false)
  }
  return (
    <ul className="chips">
      {shown.map((i) => (
        <li key={i} className="chip">
          {i}
          <button className="chip-x" aria-label={`Remove ${i}`} onClick={() => onChange(items.filter((x) => x !== i))}>
            ×
          </button>
        </li>
      ))}
      {shown.length < items.length && (
        <li>
          <button className="link small" onClick={() => setAll(true)}>
            Show all {items.length}
          </button>
        </li>
      )}
      <li>
        {adding ? (
          <input
            className="chip-input"
            autoFocus
            value={text}
            placeholder="Type and press Enter"
            aria-label="New item"
            onChange={(e) => setText(e.target.value)}
            onBlur={add}
            onKeyDown={(e) => {
              if (e.key === 'Enter') add()
              if (e.key === 'Escape') {
                setText('')
                setAdding(false)
              }
            }}
          />
        ) : (
          <button className="chip add" onClick={() => setAdding(true)}>
            + Add
          </button>
        )}
      </li>
    </ul>
  )
}
