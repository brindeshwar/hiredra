import { describe, expect, it } from 'vitest'
import type { RunJob } from '../src/renderer/api'
import { changed, checkLine, marks, percent, worthSaying } from '../src/renderer/screens/RunPage'
import { outOfTwo } from '../src/renderer/screens/OpenedJob'

const job = (id: string, ready = false): RunJob => ({
  job_id: id, title: id, company: null, location: null, score: 1.9, ready, making: false, checkable: true, stars: 5,
  first_seen_at: '2026-12-27T00:00:00Z', last_seen_at: '2026-12-27T00:00:00Z'
})

describe('the Run page', () => {
  it('shows the score as a percentage with three decimals, never under 0', () => {
    expect([percent(1.99962), percent(2), percent(-0.3), percent(null)]).toEqual(['99.981%', '100.000%', '0.000%', '-'])
  })

  it('says the page changed only when 70% or more of it would', () => {
    const shown = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j']
    expect(changed(shown, ['a', 'b', 'c', 'x'])).toBe(7)
    expect(worthSaying(shown, ['a', 'b', 'c', 'x'])).toBe(true)
    expect(worthSaying(shown, ['a', 'b', 'c', 'd'])).toBe(false)
    expect(worthSaying([], ['a'])).toBe(false) // an empty page just fills
  })

  it('keeps the order shown and takes only the green dots from the fresh page', () => {
    const got = marks([job('a'), job('b')], [job('b', true), job('z', true), job('a')])
    expect(got.map((j) => [j.job_id, j.ready])).toEqual([['a', false], ['b', true]])
  })

  it('shows the opened job score out of 2 with four decimals', () => {
    expect([outOfTwo(1.991835), outOfTwo(null)]).toEqual(['1.9918 / 2.0000', '-'])
  })

  it('says how far the open check is in plain words', () => {
    const run = (state: 'running' | 'ok', log: string[]) => ({ id: 'x', stage: 'open-check', state, exit_code: null, started_at: '', finished_at: null, log })
    expect(checkLine(run('running', ['600 job(s)', 'checked 25 of 600', 'http: x blocked (HTTP 403)']))).toBe('Checking: 25 of 600 done')
    expect(checkLine(run('running', ['http: x blocked']))).toBe('Checking…')
    expect(checkLine(run('ok', ['CHECKED 600: 40 closed and taken off, 500 open, 60 could not be looked up'])))
      .toBe('Checked 600: 40 closed and taken off, 500 still open, 60 could not be looked up.')
  })
})
