// Small shared pieces: async loading with an error line, a button that shows it is busy, and number formatting.

import { useCallback, useEffect, useState, type ReactNode } from 'react'

export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const reload = useCallback(() => {
    setLoading(true)
    load()
      .then((d) => {
        setData(d)
        setError(null)
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(reload, [reload])
  return { data, error, loading, reload }
}

export function ErrorLine({ error }: { error: string | null }) {
  return error ? <p className="error">{error}</p> : null
}

export function Busy({ onClick, children, kind = 'plain', disabled = false }: {
  onClick: () => Promise<unknown>
  children: ReactNode
  kind?: 'plain' | 'primary' | 'danger'
  disabled?: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <span className="busy">
      <button
        className={kind}
        disabled={busy || disabled}
        onClick={() => {
          setBusy(true)
          setError(null)
          onClick()
            .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
            .finally(() => setBusy(false))
        }}
      >
        {busy ? 'Working…' : children}
      </button>
      {error && <span className="error inline">{error}</span>}
    </span>
  )
}

/** Four decimals: the best jobs differ only in the third and fourth. */
export const fmtScore = (s: number | null) => (s === null || s === undefined ? '-' : s.toFixed(4))
export const fmtWhen = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '-')

/** A day given as YYYY-MM-DD, read as the computer's own day: "6 Dec". */
export function dayText(day: string | null): string {
  if (!day) return ''
  const [y, m, d] = day.slice(0, 10).split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

/** The score as a share of the best possible (2), three decimals, never under 0. */
export function percent(score: number | null): string {
  if (score === null || score === undefined) return '-'
  return `${Math.max(0, (score / 2) * 100).toFixed(3)}%`
}

/** A job's stars, 1 to 5 (#94): filled and empty, read out as "4 stars". */
export function Stars({ n }: { n: number | null | undefined }) {
  if (n === null || n === undefined) return null
  return (
    <span className="stars" role="img" aria-label={n === 1 ? '1 star' : `${n} stars`}>
      {'★'.repeat(n)}
      <span className="stars-off">{'★'.repeat(5 - n)}</span>
    </span>
  )
}
