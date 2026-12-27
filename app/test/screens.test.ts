import { describe, expect, it } from 'vitest'
import { fmtScore } from '../src/renderer/ui'
import { SCREENS } from '../src/renderer/screens'

describe('the screen registry', () => {
  it('has the screens with unique ids, titles and components, the Run page first', () => {
    expect(SCREENS.map((s) => s.id)).toEqual(['run', 'pipeline', 'jobs', 'packets', 'batches', 'apply', 'profile', 'settings'])
    expect(new Set(SCREENS.map((s) => s.id)).size).toBe(SCREENS.length)
    for (const s of SCREENS) {
      expect(s.title.length).toBeGreaterThan(0)
      expect(typeof s.component).toBe('function')
    }
  })
})

describe('a score', () => {
  it('is shown with four decimals, so close jobs can be told apart', () => {
    expect([fmtScore(1.991835), fmtScore(1.991254), fmtScore(0), fmtScore(null)]).toEqual(['1.9918', '1.9913', '0.0000', '-'])
  })
})
