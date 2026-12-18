import { describe, expect, it } from 'vitest'
import { changeRequest, problemReport, savedMessage } from '../src/renderer/screens/Profile'
import { stepOf } from '../src/renderer/screens/Rescore'

describe('the Profile screen', () => {
  it('writes the problems as a message the chat can act on', () => {
    const report = problemReport('### Exporter\n- state: done', [
      { line: 2, why: "unknown key 'state'" },
      { line: null, why: 'there is no text' }
    ])
    expect(report).toContain("- line 2 (- state: done): unknown key 'state'")
    expect(report).toContain('- there is no text')
    expect(report).toContain('send the whole entry again in one code block')
  })

  it('writes the notes on the lines as a message the chat can act on', () => {
    const line = (point: string) => ({ point, line: `The ${point} line.`, covers: [], printed: true, fresh: true, problems: [], warnings: [] })
    const message = changeRequest(
      {
        ok: false, text: '', problems: [], new_skills: [], old_lines: [], lines: [line('gateway'), line('sdk')], max_lines: 4,
        uncovered: [], blocked: ['5 lines, and the limit is 4'], notes: [], changes: [], changed: true, skills_changed: false
      },
      { gateway: ' too technical ', sdk: ' ' },
      'say it is a startup'
    )
    expect(message).toContain('- gateway ("The gateway line."): too technical\n- say it is a startup')
    expect(message).not.toContain('- sdk')
    expect(message).toContain('5 lines, and the limit is 4')
    expect(message).toContain('at most 4 lines')
  })

  it('shows the step a re-score is at', () => {
    expect(stepOf([])).toBe('Starting')
    expect(stepOf(['STEP 1 of 4: matching', 'x', 'STEP 2 of 4: updating your skills', 'log'])).toBe('Step 2 of 4: updating your skills')
  })

  it('says what a save did', () => {
    const line = (printed: boolean) => ({ point: 'a', line: 'A line.', covers: [], printed, fresh: true, problems: [], warnings: [] })
    const saved = {
      saved: true, ok: true, text: '### Exporter\n- type: project', problems: [], new_skills: [], old_lines: [], lines: [line(true), line(false)], max_lines: 4,
      uncovered: [], blocked: [], notes: [], changes: [], changed: true, skills_changed: false
    }
    expect(savedMessage('Projects', saved)).toBe('Saved Exporter. 1 line can now be printed on your résumés.')
    expect(savedMessage('Skills', { ...saved, text: '- python', lines: [] })).toBe('Saved Skills.')
    expect(savedMessage('Projects', { ...saved, saved: false })).toBe('Nothing to save: Exporter is unchanged.')
  })

  it('asks the chat to merge when there are more lines than the limit, and names the untold work', () => {
    const line = (point: string) => ({ point, line: `The ${point} line.`, covers: [], printed: true, fresh: true, problems: [], warnings: [] })
    const message = changeRequest(
      {
        ok: true, text: '', problems: [], new_skills: [], old_lines: [], lines: [line('gateway'), line('sdk')], max_lines: 1,
        uncovered: ['exports'], blocked: ['2 lines, and the limit is 1'], notes: [], changes: [], changed: true, skills_changed: false
      },
      {},
      ''
    )
    expect(message).toContain('No line tells these points: exports.')
    expect(message).toContain('one set of at most 1')
    expect(message).toContain('"- covers: name, name"')
    expect(message).toContain('every point, also those without a line')
    expect(message).not.toContain('Copy every line')
  })
})
