// The Fields row (#95, pictures 66 and 67): one chip per field listed, each with its level and a menu, like the
// résumé's skill levels. Main first. × takes a field off, + Add a field lists the others. A level that is full is
// greyed with the reason, and the last Main can't be lowered or taken off, so the limits can't be broken.

import { useEffect, useRef, useState } from 'react'
import type { FieldKey, FieldLevel, FieldLevels as Levels } from '../api'

export const LEVEL_NAME: Record<FieldLevel, string> = { main: 'Main', high: 'High', medium: 'Medium', low: 'Low' }
const ORDER: FieldLevel[] = ['main', 'high', 'medium', 'low']
const KEEP_MAIN = 'Keep one field as Main'

/** The bar beside a level: four steps, Main fills all four. */
export function Bars({ level }: { level: FieldLevel }) {
  const on = 4 - ORDER.indexOf(level)
  return (
    <span className="bars" aria-hidden="true">
      {[0, 1, 2, 3].map((k) => (
        <i key={k} className={k < on ? '' : 'off'} style={{ height: 5 + 3 * k }} />
      ))}
    </span>
  )
}

/** Why ``level`` can't be chosen for ``field`` now, or null. */
export function blocked(levels: Levels, field: FieldKey, level: FieldLevel, most: Partial<Record<FieldLevel, number>>) {
  const others = (Object.entries(levels) as [FieldKey, FieldLevel][]).filter(([f]) => f !== field)
  const limit = most[level]
  if (limit !== undefined && levels[field] !== level && others.filter(([, l]) => l === level).length >= limit) {
    return `${limit} fields are ${LEVEL_NAME[level]} already`
  }
  if (levels[field] === 'main' && level !== 'main' && !others.some(([, l]) => l === 'main')) return KEEP_MAIN
  return null
}

export function FieldLevels({ levels, names, most, onChange }: {
  levels: Levels
  names: Record<FieldKey, string>
  most: Partial<Record<FieldLevel, number>>
  onChange: (levels: Levels) => void
}) {
  const [open, setOpen] = useState<FieldKey | 'add' | null>(null)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(null)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(null)
    document.addEventListener('mousedown', away)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', away)
      document.removeEventListener('keydown', esc)
    }
  }, [open])

  const keys = Object.keys(names) as FieldKey[]
  const listed = (Object.keys(levels) as FieldKey[]).sort(
    (a, b) => ORDER.indexOf(levels[a]!) - ORDER.indexOf(levels[b]!) || keys.indexOf(a) - keys.indexOf(b)
  )
  const addable = keys.filter((f) => f !== 'other' && !(f in levels))
  const set = (f: FieldKey, l: FieldLevel) => {
    setOpen(null)
    if (levels[f] !== l) onChange({ ...levels, [f]: l })
  }
  const remove = (f: FieldKey) => {
    const next = { ...levels }
    delete next[f]
    onChange(next)
  }

  return (
    <div ref={box}>
      <ul className="chips" aria-label="Fields">
        {listed.map((f) => {
          const lastMain = blocked(levels, f, 'low', most) === KEEP_MAIN
          return (
            <li key={f} className="chip field-chip">
              {names[f]}
              <span className="pop-wrap">
                <button
                  className="level"
                  aria-haspopup="menu"
                  aria-expanded={open === f}
                  aria-label={`${names[f]}: ${LEVEL_NAME[levels[f]!]}. Change level`}
                  onClick={() => setOpen(open === f ? null : f)}
                >
                  {LEVEL_NAME[levels[f]!]} ▾
                </button>
                {open === f && (
                  <div className="pop level-menu" role="menu">
                    {ORDER.map((l) => {
                      const why = blocked(levels, f, l, most)
                      const note = levels[f] === l ? '✓' : why ?? (most[l] !== undefined ? `At most ${most[l]}` : '')
                      return (
                        <button key={l} role="menuitemradio" aria-checked={levels[f] === l} disabled={why !== null}
                          className={levels[f] === l ? 'on' : ''} onClick={() => set(f, l)}>
                          <Bars level={l} />
                          <span className="level-name">{LEVEL_NAME[l]}</span>
                          <span className="muted small">{note}</span>
                        </button>
                      )
                    })}
                  </div>
                )}
              </span>
              <button className="chip-x" aria-label={`Remove ${names[f]}`} disabled={lastMain}
                title={lastMain ? `${KEEP_MAIN}.` : undefined} onClick={() => remove(f)}>
                ×
              </button>
            </li>
          )
        })}
        {addable.length > 0 && (
          <li className="pop-wrap">
            <button className="chip add" aria-haspopup="menu" aria-expanded={open === 'add'} onClick={() => setOpen(open === 'add' ? null : 'add')}>
              + Add a field
            </button>
            {open === 'add' && (
              <div className="pop level-menu" role="menu">
                {addable.map((f) => (
                  <button key={f} role="menuitem" onClick={() => set(f, 'low')}>
                    {names[f]}
                  </button>
                ))}
              </div>
            )}
          </li>
        )}
      </ul>
      <p className="muted small">Fields not listed count least.</p>
    </div>
  )
}
