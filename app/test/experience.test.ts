import { describe, expect, it } from 'vitest'
import type { ExperienceView } from '../src/renderer/api'
import { experienceBody, lines } from '../src/renderer/screens/Experience'

const view: ExperienceView = {
  level: '0-2',
  internships: true,
  levels: ['student', '0-2', '2-5', '5-8', '8+'],
  internship_levels: ['student', '0-2'],
  sets: {
    years: { from: 'level', value: 2 },
    title_words: { from: 'level', value: ['senior', 'lead', 'principal', 'staff', 'architect', 'manager', 'head', 'director', 'vp', 'chief'] },
    opening_words: { from: 'level', value: ['senior'] },
    numbers_from: { from: 'level', value: 3 },
    phrases: { from: 'hand', value: ['lead a team', 'direct reports', 'mentor junior engineers', 'own the roadmap'] },
    phrases_needed: { from: 'level', value: 2 }
  }
}

describe('the Experience page', () => {
  it('saves the level, internships, and only the lists changed by hand', () => {
    expect(experienceBody(view)).toEqual({
      level: '0-2',
      internships: true,
      by_hand: { phrases: ['lead a team', 'direct reports', 'mentor junior engineers', 'own the roadmap'] }
    })
  })

  it('says what the lists drop', () => {
    expect(lines(view.sets)).toEqual([
      'Jobs asking for more than 2 years drop out',
      'Titles dropped: senior, lead, principal, staff, architect, manager, head, director and 2 more',
      '"Engineer III" and up drops; II is judged by the years asked',
      'Jobs that say 2 or more of "lead a team", "direct reports", "mentor junior engineers" and 1 more drop'
    ])
    const none = { ...view.sets, years: { from: 'level' as const, value: null }, title_words: { from: 'level' as const, value: [] }, numbers_from: { from: 'level' as const, value: null }, phrases: { from: 'level' as const, value: [] } }
    expect(lines(none)).toEqual([
      'No job drops for the years it asks',
      'No title drops for a level word',
      'No title drops for a level number',
      'No job drops for what it says'
    ])
  })
})
