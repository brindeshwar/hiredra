import { describe, expect, it } from 'vitest'
import type { LocationView } from '../src/renderer/api'
import { locationBody, placeNote, searchNote } from '../src/renderer/screens/Location'

const view: LocationView = {
  remote: { use: true, worldwide: false, countries: ['India'] },
  hybrid: { use: true, places: ['Bengaluru, India', 'Pune, India'] },
  onsite: { use: false, places: ['India'] },
  english_only: true,
  search_in: 'India',
  search_options: [{ name: 'India', indeed: true }, { name: 'Bhutan', indeed: false }]
}

describe('the Location page', () => {
  it('saves the answers, not the search options', () => {
    expect(locationBody(view)).toEqual({
      remote: { use: true, worldwide: false, countries: ['India'] },
      hybrid: { use: true, places: ['Bengaluru, India', 'Pune, India'] },
      onsite: { use: false, places: ['India'] },
      english_only: true,
      search_in: 'India'
    })
  })

  it('says what Indeed and LinkedIn will do', () => {
    expect(searchNote(view)).toBeNull()
    expect(searchNote({ ...view, search_in: 'Bhutan' })).toBe('Indeed has no site for Bhutan. LinkedIn searches it alone.')
    expect(searchNote({ ...view, search_options: [], search_in: null })).toBe('Add a place to search Indeed and LinkedIn.')
  })

  it('says when a kind of job drops', () => {
    expect(placeNote(false, ['India'], 'On-site', 'usual')).toBe('Off: on-site jobs drop.')
    expect(placeNote(true, [], 'Hybrid', 'usual')).toBe('No places yet. Hybrid jobs drop until you add one.')
    expect(placeNote(true, ['India'], 'Hybrid', 'usual')).toBe('usual')
  })
})
