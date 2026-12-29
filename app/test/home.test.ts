import { describe, expect, it } from 'vitest'
import type { AppItem } from '../src/renderer/api'
import { rows } from '../src/renderer/screens/Home'
import { lastLine, took } from '../src/renderer/screens/RunAdvanced'
import { dayText } from '../src/renderer/ui'

const item = (job_id: string, day: string, stage: AppItem['stage'], tabs: AppItem['tabs'], needs: AppItem['needs'] = null): AppItem => ({
  job_id, title: job_id, company: 'Acme', location: null, stage, label: stage, reason: null, applied: day, day, needs, tabs
})

const items = [
  item('a', '2026-12-06', 'waiting', ['active', 'waiting'], { kind: 'no_answer', line: 'No answer for 23 days' }),
  item('b', '2026-12-12', 'interview', ['active', 'interviews']),
  item('c', '2026-12-20', 'replied', ['active', 'waiting']),
  item('d', '2026-12-01', 'rejected', ['closed'])
]
const ids = (list: AppItem[]) => list.map((i) => i.job_id)

describe('the list on Home', () => {
  it('shows one tab, newest first or oldest first', () => {
    expect(ids(rows(items, 'active', new Set(), null, true))).toEqual(['c', 'b', 'a'])
    expect(ids(rows(items, 'active', new Set(), null, false))).toEqual(['a', 'b', 'c'])
    expect(ids(rows(items, 'closed', new Set(), null, true))).toEqual(['d'])
  })
  it('keeps the kinds the filter chose, and one "Needs you" reason', () => {
    expect(ids(rows(items, 'active', new Set(['waiting', 'replied']), null, true))).toEqual(['c', 'a'])
    expect(ids(rows(items, 'active', new Set(), 'no_answer', true))).toEqual(['a'])
  })
  it('writes a day as the day and the month', () => {
    expect([dayText('2026-12-06'), dayText(null)]).toEqual(['6 Dec', ''])
  })
})

describe('Run one step', () => {
  it('says how long the latest run of a step took', () => {
    expect(took('2026-12-28T10:00:00Z', '2026-12-28T12:04:00Z')).toBe('2 h 4 min')
    expect(took('2026-12-28T10:00:00Z', '2026-12-28T10:03:20Z')).toBe('3 min')
    expect(took('2026-12-28T10:00:00Z', '2026-12-28T10:00:20Z')).toBe('under a minute')
    expect(lastLine(undefined)).toBe('Not run since the app started')
    const run = { id: 'r', stage: 'filter', state: 'ok' as const, exit_code: 0, started_at: '2026-12-28T10:00:00Z',
      finished_at: '2026-12-28T10:03:00Z', log: [] }
    expect(lastLine(run)).toBe('Last: 28 Dec, 3 min')
    expect(lastLine({ ...run, state: 'failed', exit_code: 1 })).toBe('Last: 28 Dec, did not finish')
  })
})
