import { describe, expect, it } from 'vitest'
import { runLines, timeLeft } from '../src/renderer/screens/RunBox'

describe('the time left', () => {
  it('is a rounded guess', () => {
    expect([100, 300, 1500, 3400, 5000, 7400, 9100, 16000].map(timeLeft)).toEqual([
      'a few minutes left', 'about 5 minutes left', 'about 25 minutes left', 'about an hour left', 'about 1.5 hours left',
      'about 2 hours left', 'about 2.5 hours left', 'about 4.5 hours left'
    ])
  })
})

describe('the run box', () => {
  it('says what the run does while it searches', () => {
    const lines = runLines({
      state: 'running', searching: true, step: 'scoring', seconds_left: 7200, good: 1, ready: 0,
      search: { done: 1204, total: 16410, reading: ['Acme', 'Globex'], seconds_left: 6900 }
    })
    expect(lines).toEqual([
      'Searching, about 2 hours left', '1 good new job, 0 with résumé and letter ready',
      '1,204 of 16,410 job pages read. Now: Acme, Globex', 'Scoring the new jobs, while the search goes on'
    ])
  })
  it('needs no numbers to start with', () => {
    expect(runLines({ state: 'running', searching: true })[0]).toBe('Searching')
    expect(runLines({ state: 'running', searching: false, step: 'new-packets' })[0]).toBe('Making résumés and letters for the best jobs')
    expect(runLines({ state: 'never' })[0]).toBe('Find new jobs')
  })
  it('says what Run will do after a stop', () => {
    expect(runLines({ state: 'stopped', goes_on: true, good: 12, ready: 3 })[0]).toBe('Stopped. Run goes on from here.')
    expect(runLines({ state: 'stopped', goes_on: false })[0]).toBe('Stopped. Run starts a new search.')
  })
})
