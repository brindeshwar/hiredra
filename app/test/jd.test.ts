import { describe, expect, it } from 'vitest'
import { formatJd } from '../src/renderer/jd'

describe('formatJd', () => {
  it('finds markdown headings, escaped bullets and underlined headings', () => {
    const text = '###### **Real Products**\n\nBuild things used widely\n\n**What you will do:**\n\\- Write Python\n\\- Ship it\n\n**150\\+**\n---------\nProjects delivered'
    expect(formatJd(text)).toEqual([
      { kind: 'h', text: 'Real Products' },
      { kind: 'p', text: 'Build things used widely' },
      { kind: 'h', text: 'What you will do' },
      { kind: 'ul', items: ['Write Python', 'Ship it'] },
      { kind: 'h', text: '150+' },
      { kind: 'p', text: 'Projects delivered' }
    ])
  })

  it('reads plain board text: a short line alone is a heading, lines run into paragraphs', () => {
    const text = 'Position Overview\n\nWe build tools.\nThey help people.\n\nRequirements:\n1. Two years of Python\n2) SQL\n\nNICE TO HAVE\n• Docker'
    expect(formatJd(text)).toEqual([
      { kind: 'h', text: 'Position Overview' },
      { kind: 'p', text: 'We build tools. They help people.' },
      { kind: 'h', text: 'Requirements' },
      { kind: 'ul', items: ['Two years of Python', 'SQL'] },
      { kind: 'h', text: 'NICE TO HAVE' },
      { kind: 'ul', items: ['Docker'] }
    ])
  })

  it('keeps every word and copes with nothing', () => {
    expect(formatJd(null)).toEqual([])
    expect(formatJd('A line ending in a stop.')).toEqual([{ kind: 'p', text: 'A line ending in a stop.' }])
    expect(formatJd('Python \\& LangGraph \\(RAG\\) at 4\\+ teams.')).toEqual([{ kind: 'p', text: 'Python & LangGraph (RAG) at 4+ teams.' }])
  })
})
