// A job description set out by code, no model (decision #83): headings, lists and paragraphs found in the text as the
// job site gave it. Indeed and LinkedIn text comes markdown-escaped ("\- item", "4\+ years"); company boards give
// plain lines. Nothing is added or reworded: a line is only sorted into a heading, a list item or a paragraph.

export type Block = { kind: 'h'; text: string } | { kind: 'p'; text: string } | { kind: 'ul'; items: string[] }

const BULLET = /^(?:[-*•·▪●◦‣–]|\d{1,2}[.)])\s+/
const MD_HEADING = /^#{1,6}\s+/
const WHOLE_BOLD = /^\*\*(.+?)\*\*:?$/
const RULE = /^(?:=|-){3,}$/

/** "\-" -> "-", "**x**" kept for the heading check, other markdown emphasis dropped. */
function unescape(line: string): string {
  return line.replace(/\\([!-/:-@[-`{-~])/g, '$1').trim()
}

const clean = (s: string) => s.replace(/\*\*(.+?)\*\*/g, '$1').replace(/__(.+?)__/g, '$1').trim()

function isHeading(line: string): string | null {
  if (MD_HEADING.test(line)) return clean(line.replace(MD_HEADING, ''))
  const bold = WHOLE_BOLD.exec(line)
  if (bold) return clean(bold[1]).replace(/:$/, '')
  if (line.length <= 60 && /[:：]$/.test(line) && !/[.!?]\s/.test(line)) return clean(line.slice(0, -1))
  const letters = line.replace(/[^A-Za-z]/g, '')
  if (line.length <= 60 && letters.length >= 3 && letters === letters.toUpperCase()) return clean(line)
  return null
}

export function formatJd(text: string | null | undefined): Block[] {
  const blocks: Block[] = []
  let para: string[] = []
  let list: string[] = []
  const flush = () => {
    // a short line standing alone with no end mark is a heading ("Position Overview")
    // (not right under another heading: there it is that heading's one line)
    const alone = para.length === 1 && para[0].length <= 50 && !/[.,;!?。]$/.test(para[0])
    if (alone && blocks.at(-1)?.kind !== 'h') blocks.push({ kind: 'h', text: clean(para[0]) })
    else if (para.length) blocks.push({ kind: 'p', text: clean(para.join(' ')) })
    if (list.length) blocks.push({ kind: 'ul', items: list })
    para = []
    list = []
  }
  for (const raw of (text ?? '').replace(/\r\n?/g, '\n').split('\n')) {
    const line = unescape(raw)
    if (!line) {
      flush()
      continue
    }
    if (RULE.test(line)) {
      // a line of "=" or "-" under a line makes it a heading; on its own it is a divider
      const above = para.pop()
      flush()
      if (above) blocks.push({ kind: 'h', text: clean(above).replace(/:$/, '') })
      continue
    }
    const heading = isHeading(line)
    if (heading !== null && !BULLET.test(line)) {
      flush()
      if (heading) blocks.push({ kind: 'h', text: heading })
      continue
    }
    if (BULLET.test(line) && !/^\*\*/.test(line)) {
      if (para.length) {
        blocks.push({ kind: 'p', text: clean(para.join(' ')) })
        para = []
      }
      list.push(clean(line.replace(BULLET, '')))
      continue
    }
    if (list.length) {
      blocks.push({ kind: 'ul', items: list })
      list = []
    }
    para.push(line)
  }
  flush()
  return blocks
}
