import { describe, expect, it } from 'vitest'
import type { FieldLevels, RolesView } from '../src/renderer/api'
import { blocked } from '../src/renderer/screens/FieldLevels'
import { body } from '../src/renderer/screens/Roles'

const fields: FieldLevels = { agent_llm: 'main', backend: 'medium', data: 'medium', ml: 'medium', generic_swe: 'low' }
const most = { main: 2, high: 2 }
const view: RolesView = {
  picked: [{ name: 'AI Engineer', field: 'agent_llm' }],
  related: [
    { name: 'Applied AI Engineer', field: 'agent_llm', ticked: true },
    { name: 'Full Stack AI Engineer', field: 'agent_llm', ticked: false }
  ],
  posted: { indeed: 14, linkedin: 7 },
  sets: {
    indeed: { from: 'roles', value: ['AI Engineer', 'Applied AI Engineer'] },
    linkedin: { from: 'hand', value: ['LLM Engineer'] },
    titles: { from: 'roles', value: null },
    fields: { from: 'roles', value: fields }
  },
  fields: { agent_llm: 'AI agents and LLMs', backend: 'Backend', data: 'Data', ml: 'Machine learning', generic_swe: 'Software in general', other: 'Other' },
  field_levels: ['main', 'high', 'medium', 'low'],
  field_most: most,
  caps: { indeed: 8, linkedin: 4 }
}

describe('the Roles page', () => {
  it('saves the picked and ticked roles, and only the lists changed by hand', () => {
    expect(body(view)).toEqual({
      picked: ['AI Engineer'],
      also: ['Applied AI Engineer'],
      posted: { indeed: 14, linkedin: 7 },
      by_hand: { linkedin: ['LLM Engineer'] }
    })
  })

  it('keeps the field levels within their limits', () => {
    expect(blocked(fields, 'backend', 'main', most)).toBeNull() // a second Main is allowed
    const twoMain: FieldLevels = { ...fields, backend: 'main' }
    expect(blocked(twoMain, 'data', 'main', most)).toBe('2 fields are Main already')
    expect(blocked(twoMain, 'backend', 'main', most)).toBeNull() // its own level
    expect(blocked({ ...fields, backend: 'high', data: 'high' }, 'ml', 'high', most)).toBe('2 fields are High already')
    expect(blocked(fields, 'agent_llm', 'medium', most)).toBe('Keep one field as Main')
    expect(blocked(twoMain, 'agent_llm', 'medium', most)).toBeNull() // another Main is left
  })
})
