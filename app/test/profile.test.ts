import { describe, expect, it } from 'vitest'
import { diffKind, problemReport } from '../src/renderer/screens/Profile'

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

  it('tells added, removed and unchanged lines apart', () => {
    expect(['@@ -1 +1 @@', '+- what: x', '-- what: y', ' - how: z'].map(diffKind)).toEqual(['place', 'added', 'removed', 'same'])
  })
})
