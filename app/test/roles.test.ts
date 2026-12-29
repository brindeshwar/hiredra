import { describe, expect, it } from 'vitest'
import type { RolesView } from '../src/renderer/api'
import { body } from '../src/renderer/screens/Roles'

const fields = { agent_llm: 1, backend: 0.5, data: 0.5, ml: 0.5, generic_swe: 0.25, other: 0 }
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
})
