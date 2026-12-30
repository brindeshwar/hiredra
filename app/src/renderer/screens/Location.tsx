// Settings, Location (picture 37; decisions #86, #92): remote, hybrid and on-site, each on or off with its own places.
// A remote job is kept when it is open anywhere, or open to the chosen countries (Worldwide: the hybrid and on-site
// ones). A job that does not say how it is worked counts as on-site. Every change is saved at once.

import { useEffect, useRef, useState } from 'react'
import type { Api, LibraryPlace, LocationSave, LocationView } from '../api'
import { ErrorLine } from '../ui'

/** The page's state as the service saves it. */
export function locationBody(v: LocationView): LocationSave {
  return { remote: v.remote, hybrid: v.hybrid, onsite: v.onsite, english_only: v.english_only, search_in: v.search_in }
}

/** The line under the search country: what Indeed and LinkedIn will do. */
export function searchNote(v: LocationView): string | null {
  if (v.search_options.length === 0) return 'Add a place to search Indeed and LinkedIn.'
  const chosen = v.search_options.find((o) => o.name === v.search_in)
  if (chosen && !chosen.indeed) return `Indeed has no site for ${chosen.name}. LinkedIn searches it alone.`
  return null
}

export function Location({ api }: { api: Api }) {
  const [view, setView] = useState<LocationView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    api.location().then(setView, (e: Error) => setError(e.message))
  }, [api])

  if (!view) return <ErrorLine error={error} />
  const b = locationBody(view)
  const save = (next: LocationSave) => {
    setSaved(false)
    api.saveLocation(next).then(
      (v) => {
        setView(v)
        setError(null)
        setSaved(true)
      },
      (e: Error) => setError(`Location not saved: ${e.message}`)
    )
  }
  const note = searchNote(view)

  return (
    <div className="settings-page">
      <h1>Location</h1>
      <p className="muted">Where you can work: remote, hybrid and on-site, each with its own places.</p>

      <div className="place-row">
        <Switch label="Remote" on={b.remote.use} onChange={(use) => save({ ...b, remote: { ...b.remote, use } })} />
        <div className={b.remote.use ? '' : 'off'}>
          <div className="radios">
            <label>
              <input
                type="radio"
                name="remote-to"
                checked={b.remote.worldwide}
                onChange={() => save({ ...b, remote: { ...b.remote, worldwide: true } })}
              />
              Worldwide
            </label>
            <label>
              <input
                type="radio"
                name="remote-to"
                checked={!b.remote.worldwide}
                onChange={() => save({ ...b, remote: { ...b.remote, worldwide: false } })}
              />
              Open to these countries
            </label>
          </div>
          {!b.remote.worldwide && (
            <Places
              api={api}
              countriesOnly
              items={b.remote.countries}
              onChange={(countries) => save({ ...b, remote: { ...b.remote, countries } })}
            />
          )}
          <p className="muted small">
            {!b.remote.use
              ? 'Off: remote jobs drop.'
              : b.remote.worldwide
                ? 'Kept when open anywhere, or open to your hybrid and on-site countries.'
                : 'A remote job that says "US only" drops; one open worldwide stays.'}
          </p>
        </div>
      </div>

      <div className="place-row">
        <Switch label="Hybrid" on={b.hybrid.use} onChange={(use) => save({ ...b, hybrid: { ...b.hybrid, use } })} />
        <div className={b.hybrid.use ? '' : 'off'}>
          <Places api={api} items={b.hybrid.places} onChange={(places) => save({ ...b, hybrid: { ...b.hybrid, places } })} />
          <p className="muted small">{placeNote(b.hybrid.use, b.hybrid.places, 'Hybrid', 'Cities you can reach a few days a week.')}</p>
        </div>
      </div>

      <div className="place-row">
        <Switch label="On-site" on={b.onsite.use} onChange={(use) => save({ ...b, onsite: { ...b.onsite, use } })} />
        <div className={b.onsite.use ? '' : 'off'}>
          <Places api={api} items={b.onsite.places} onChange={(places) => save({ ...b, onsite: { ...b.onsite, places } })} />
          <p className="muted small">
            {placeNote(b.onsite.use, b.onsite.places, 'On-site', "Anywhere in these places. Jobs that don't say how they're worked count here.")}
          </p>
        </div>
      </div>

      <div className="place-row fixed">
        <div>Location not given</div>
        <p className="muted small">Kept: the job may still fit.</p>
      </div>

      <div className="set-row">
        <div>Only jobs written in English</div>
        <Switch label="Only jobs written in English" hideLabel on={b.english_only} onChange={(english_only) => save({ ...b, english_only })} />
      </div>

      <div className="set-row">
        <div>
          <div>Indeed and LinkedIn search in</div>
          <div className="muted small">From your places</div>
        </div>
        <div>
          {view.search_options.length > 0 && (
            <select
              aria-label="Indeed and LinkedIn search in"
              value={view.search_in ?? ''}
              onChange={(e) => save({ ...b, search_in: e.target.value })}
            >
              {view.search_options.map((o) => (
                <option key={o.name} value={o.name}>
                  {o.name}
                </option>
              ))}
            </select>
          )}
          {note && <p className="muted small">{note}</p>}
        </div>
      </div>
      <ErrorLine error={error} />
      {saved && !error && <p className="muted small" role="status">Saved</p>}
    </div>
  )
}

export function placeNote(use: boolean, places: string[], kind: string, usual: string): string {
  if (!use) return `Off: ${kind.toLowerCase()} jobs drop.`
  if (places.length === 0) return `No places yet. ${kind} jobs drop until you add one.`
  return usual
}

function Switch({ label, on, onChange, hideLabel = false }: {
  label: string
  on: boolean
  onChange: (on: boolean) => void
  hideLabel?: boolean
}) {
  return (
    <button className="switch-line" role="switch" aria-checked={on} aria-label={hideLabel ? label : undefined} onClick={() => onChange(!on)}>
      <span className={on ? 'switch on' : 'switch'} aria-hidden="true" />
      {!hideLabel && <strong>{label}</strong>}
    </button>
  )
}

function Places({ api, items, onChange, countriesOnly = false }: {
  api: Api
  items: string[]
  onChange: (items: string[]) => void
  countriesOnly?: boolean
}) {
  const [adding, setAdding] = useState(false)
  const [text, setText] = useState('')
  const [found, setFound] = useState<LibraryPlace[]>([])
  const [at, setAt] = useState(0)
  const asked = useRef(0)

  useEffect(() => {
    const q = text.trim()
    if (!q) {
      setFound([])
      return
    }
    const n = ++asked.current
    api.searchPlaces(q, countriesOnly).then((r) => n === asked.current && (setFound(r), setAt(0)), () => setFound([]))
  }, [api, text, countriesOnly])

  const close = () => {
    setText('')
    setFound([])
    setAdding(false)
  }
  const pick = (name: string) => {
    if (!items.includes(name)) onChange([...items, name])
    close()
  }
  return (
    <ul className="chips places">
      {items.map((i) => (
        <li key={i} className="chip">
          {i}
          <button className="chip-x" aria-label={`Remove ${i}`} onClick={() => onChange(items.filter((x) => x !== i))}>
            ×
          </button>
        </li>
      ))}
      <li className="place-add">
        {adding ? (
          <>
            <input
              className="chip-input"
              autoFocus
              value={text}
              placeholder={countriesOnly ? 'Type a country' : 'Type a country or city'}
              aria-label={countriesOnly ? 'Add a country' : 'Add a place'}
              role="combobox"
              aria-expanded={found.length > 0}
              autoComplete="off"
              onChange={(e) => setText(e.target.value)}
              onBlur={() => setTimeout(close, 150)}
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') setAt((i) => Math.min(i + 1, found.length - 1))
                else if (e.key === 'ArrowUp') setAt((i) => Math.max(i - 1, 0))
                else if (e.key === 'Enter' && found[at]) pick(found[at].name)
                else if (e.key === 'Escape') close()
                else return
                e.preventDefault()
              }}
            />
            {found.length > 0 && (
              <ul className="role-results" role="listbox">
                {found.map((p, i) => (
                  <li key={p.name} role="option" aria-selected={i === at}>
                    <button
                      className={i === at ? 'picked' : ''}
                      onMouseEnter={() => setAt(i)}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => pick(p.name)}
                    >
                      <span>{p.name}</span>
                      <span className="muted small">{p.kind === 'country' ? 'Country' : 'City'}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {text.trim() && found.length === 0 && <p className="muted small">No place by that name in the library.</p>}
          </>
        ) : (
          <button className="chip add" onClick={() => setAdding(true)}>
            + Add
          </button>
        )}
      </li>
    </ul>
  )
}
