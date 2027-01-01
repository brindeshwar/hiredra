import { describe, expect, it } from 'vitest'
import type { AvoidGroup, ResumeView } from '../src/renderer/api'
import { cardNote, resumeBody, withField, withoutWord, withWord } from '../src/renderer/screens/Resume'

const group = (kind: AvoidGroup['kind'], ticked: boolean, words: string[], set_by: AvoidGroup['set_by'] = null): AvoidGroup => ({
  kind, name: kind, ticked, words, examples: words.slice(0, 3), refused: kind === 'seniority' || kind === 'fields', set_by, answers_tick: ticked
})

const view: ResumeView = {
  given: true,
  projects: 4,
  resumes_per_run: 25,
  days: 14,
  limits: { projects: [1, 6], resumes_per_run: [1, 100], days: [1, 60] },
  groups: [
    group('vague', true, ['responsible for', 'worked on', 'helped', 'assisted']),
    group('buzzword', true, ['leveraged']),
    group('self_praise', true, ['passionate']),
    group('seniority', true, ['led a team', 'managed'], 'experience'),
    group('filler', false, []),
    group('fields', true, ['full stack', 'frontend'], 'roles')
  ],
  by_answers: true,
  removed: ['robust'],
  added: [],
  own: ['delve'],
  added_fields: ['DevOps Engineer']
}

describe('the Résumé page', () => {
  it('saves the ticks and the word changes, not the words', () => {
    expect(resumeBody(view)).toEqual({
      projects: 4, resumes_per_run: 25, days: 14,
      avoid: { vague: true, buzzword: true, self_praise: true, seniority: true, filler: false, fields: true },
      removed: ['robust'], added: [], own: ['delve'], added_fields: ['DevOps Engineer']
    })
  })

  it('names a few words and the answer that sets a kind', () => {
    expect(cardNote(view.groups[0])).toBe('responsible for, worked on, helped')
    expect(cardNote(view.groups[3])).toBe('led a team, managed. Set by your experience.')
    expect(cardNote(view.groups[4])).toBe('')
  })

  it('puts a picked word back, or adds it with its kind', () => {
    const b = resumeBody(view)
    expect(withWord(b, 'Robust', 'buzzword').removed).toEqual([])
    expect(withWord(b, 'very', 'filler').added).toEqual(['very'])
    expect(withWord(b, 'synergy', 'buzzword')).toBe(b) // its kind is ticked: already in use
    expect(withoutWord(b, 'helped', 'vague').removed).toEqual(['robust', 'helped'])
    expect(withoutWord({ ...b, added: ['very'] }, 'very', 'filler').added).toEqual([])
    expect(withoutWord(b, 'delve', 'own').own).toEqual([])
  })

  it('adds a field from the roles or as typed, and takes it off again', () => {
    const b = resumeBody(view)
    const fields = view.groups[5].words
    expect(withField(b, 'embedded', fields).added_fields).toEqual(['DevOps Engineer', 'embedded'])
    expect(withField(b, 'Frontend', fields)).toBe(b) // already in use
    expect(withField({ ...b, removed: ['qa'] }, 'QA', fields).removed).toEqual([])
    expect(withoutWord(b, 'devops engineer', 'fields').added_fields).toEqual([])
    expect(withoutWord(b, 'frontend', 'fields').removed).toEqual(['robust', 'frontend'])
  })
})
