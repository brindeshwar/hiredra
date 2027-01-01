// Profile: what every résumé and score is built from. One entry or section at a time: copy a prompt, paste the chat's
// answer, read what is new, compare the lines printed today with the rewritten ones, choose a set, save. The Python
// side checks everything and keeps the old file; this screen only shows its answer.

import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Api, ProfileCheck, ProfileEdit, ProfileLine, ProfileProblem, ProfileSection, PromptKind } from '../api'
import { Busy, ErrorLine, fmtWhen, useLoad } from '../ui'
import type { ScreenProps } from './index'
import { Rescore } from './Rescore'

export type Open = { section: string; name?: string; text: string }
type Done = (message: string, undo?: string | null) => void

/** The sections a new entry can be added to, with the prompt that asks a chat for one. */
const ADD: Record<string, { label: string; kind?: PromptKind }> = {
  Education: { label: 'Add a degree' },
  Certifications: { label: 'Add a certificate', kind: 'certification' },
  Experience: { label: 'Add a job', kind: 'job' },
  Projects: { label: 'Add a project', kind: 'project' }
}
const LEVELS = ['strong', 'working', 'familiar'] as const

/** The problems as a message for the chat that wrote the answer, each with the line it is about. */
export function problemReport(text: string, problems: ProfileProblem[]): string {
  const lines = text.split('\n')
  const listed = problems.map((p) => (p.line === null ? `- ${p.why}` : `- line ${p.line} (${lines[p.line - 1] ?? ''}): ${p.why}`))
  return `The program that reads your answer found these problems:\n${listed.join('\n')}\nFix only these and send the whole entry again in one code block.`
}

/** The owner's notes on the lines, as a message for the chat that wrote them. */
export function changeRequest(checked: ProfileCheck, notes: Record<string, string>, general: string): string {
  const asked = checked.lines.filter((l) => notes[l.point]?.trim()).map((l) => `- ${l.point} ("${l.line}"): ${notes[l.point].trim()}`)
  const over = checked.lines.filter((l) => l.printed).length > checked.max_lines
  const steps = [
    `Write the lines again as one set of at most ${checked.max_lines}:`,
    `1. Put all the work, old and new, into at most ${checked.max_lines} groups that belong together.`,
    '2. For each group write one line on its main point that really speaks of all the group\'s work, and name the group\'s other points under it in "- covers: name, name".',
    '3. Give no other point a "line".',
    'Every number in a line must be in the facts of its point or of a point it covers. Never write unfinished work as finished.'
  ]
  const parts = [
    'Please change the résumé lines of this entry.',
    ...asked,
    ...(general.trim() ? [`- ${general.trim()}`] : []),
    ...checked.blocked.map((b) => `- The program that reads your answer refuses this: ${b}`),
    ...(checked.uncovered.length > 0 ? [`- No line tells these points: ${checked.uncovered.join(', ')}. Work the important ones into a line.`] : []),
    ...(over
      ? steps
      : [`Keep at most ${checked.max_lines} lines that together still tell all the important work, and only true facts. If a line tells other points too, name them under it in "- covers: name, name". Copy every line I did not mention word for word, unless it must change to fit.`]),
    'Send the whole entry again in one code block: every point, also those without a line, with its what, proof, how, skills and status word for word.'
  ]
  return parts.join('\n')
}

/** What a save did, for the owner who has just pressed the button. */
export function savedMessage(section: string, r: ProfileCheck & { saved: boolean }): string {
  const what = /^### (.+)/.exec(r.text)?.[1].trim() ?? (section || 'Name and contact') // an entry is called by its own name
  if (!r.saved) return `Nothing to save: ${what} is unchanged.`
  const n = r.lines.filter((l) => l.printed).length
  return r.lines.length === 0 ? `Saved ${what}.` : `Saved ${what}. ${count(n, 'line')} can now be printed on your résumés.`
}

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function ProfileScreen({ api }: ScreenProps) {
  const profile = useLoad(() => api.profile(), [])
  const [open, setOpen] = useState<Open | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const [said, setSaid] = useState<{ text: string; undo?: string | null } | null>(null)
  const [exported, setExported] = useState<{ files: string[]; pages: number | null } | null>(null)
  const p = profile.data
  const top = useRef<HTMLElement>(null)
  useEffect(() => {
    if (said) top.current?.scrollIntoView({ block: 'start' }) // the button just pressed was far down another page
  }, [said])

  const done: Done = (message, undo) => {
    setSaid({ text: message, undo })
    setExported(null) // the files are of the profile before this change
    setOpen(null)
    setShowHistory(false)
    profile.reload()
  }
  if (p && open) {
    return <Editor api={api} base={p.hash} open={open} onBack={() => setOpen(null)} onSaved={done} />
  }
  const show = (o: Open) => {
    setSaid(null)
    setOpen(o)
  }
  return (
    <section ref={top}>
      <header className="screen-head">
        <h1>Profile</h1>
        <div>
          {p?.updated && <span className="muted small">Updated {p.updated} </span>}
          <Busy disabled={!p} onClick={async () => setExported(await api.exportProfile())}>Export résumé</Busy>{' '}
          <button onClick={() => setShowHistory(!showHistory)}>{showHistory ? 'Close history' : 'History'}</button>
        </div>
      </header>
      {said && (
        <div className="note said profile-row" role="status">
          <strong>✓ {said.text}</strong>
          {said.undo && p && (
            <Busy
              disabled={profile.loading} // until then the screen still holds the file from before the save
              onClick={async () => {
                await api.restoreProfile(said.undo!, p.hash)
                done('Undone. The profile is as it was before.')
              }}
            >
              Undo
            </Busy>
          )}
        </div>
      )}
      {exported && (
        <div className="note profile-row">
          <span>
            <strong>✓ Exported{exported.pages ? ` on ${count(exported.pages, 'page')}` : ''}.</strong> Your résumé for no particular job: the lines that best show your core skills. A job's own résumé is made when you open the job on the Run page.
            {!exported.files.includes('resume.pdf') && ' No PDF: this computer could not make one from the Word file.'}
          </span>
          <span className="buttons">
            {exported.files.map((f) => <Busy key={f} onClick={() => api.openExport(f)}>{f.endsWith('.pdf') ? 'Open PDF' : 'Open Word file'}</Busy>)}
          </span>
        </div>
      )}
      <ErrorLine error={profile.error} />
      {p && <Rescore api={api} base={p.hash} />}
      {showHistory && p && <History api={api} base={p.hash} onRestored={done} />}
      {p?.sections.map((s) => <Section key={s.section} api={api} base={p.hash} section={s} show={show} onRemoved={done} />)}
    </section>
  )
}

function Section({ api, base, section: s, show, onRemoved }: {
  api: Api
  base: string
  section: ProfileSection
  show: (o: Open) => void
  onRemoved: Done
}) {
  const [asking, setAsking] = useState<string | null>(null)
  const remove = async (name: string) => {
    const r = await api.saveProfile({ section: s.section, name, text: '', skills: {}, approve: null, base })
    if (!r.ok) throw new Error(r.problems.map((x) => x.why).join('; '))
    onRemoved(`Removed ${name}.`, r.version)
  }
  const add = ADD[s.section]
  const title = s.section || 'Name and contact'
  return (
    <div className="batch">
      <div className="profile-row">
        <h2>{title}</h2>
        {s.text !== null && <button aria-label={`Edit ${title}`} onClick={() => show({ section: s.section, text: s.text! })}>Edit</button>}
        {add && <button onClick={() => show({ section: s.section, text: '' })}>{add.label}</button>}
      </div>
      {s.entries.map((e) => (
        <div key={e.name} className="profile-row entry">
          <div>
            <strong>{e.name}</strong>{' '}
            {e.points > 0 && (
              <span className="muted small">
                {count(e.points, 'point')}
                {s.section !== 'Evidence' && `, ${count(e.lines, 'approved line')}`}
              </span>
            )}
          </div>
          {asking === e.name ? (
            <div className="buttons">
              <span>Remove it? You can undo this.</span>
              <Busy kind="danger" onClick={() => remove(e.name)}>Yes, remove</Busy>
              <button onClick={() => setAsking(null)}>Keep</button>
            </div>
          ) : (
            <div className="buttons">
              <button aria-label={`Edit ${e.name}`} onClick={() => show({ section: s.section, name: e.name, text: e.text })}>Edit</button>
              <button aria-label={`Remove ${e.name}`} className="danger" onClick={() => setAsking(e.name)}>Remove</button>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

function History({ api, base, onRestored }: { api: Api; base: string; onRestored: Done }) {
  const versions = useLoad(() => api.profileHistory(), [])
  return (
    <div className="batch">
      <h2>History</h2>
      <p className="muted small">Each is the whole profile as it was until that time. Restoring one keeps today's version here too.</p>
      <ErrorLine error={versions.error} />
      {versions.data?.length === 0 && <p className="muted">No earlier versions yet. The first save makes one.</p>}
      {versions.data?.map((v) => (
        <div key={v.version} className="profile-row entry">
          <span>Until {fmtWhen(v.replaced_at)}</span>
          <Busy
            onClick={async () => {
              await api.restoreProfile(v.version, base)
              onRestored(`Restored the profile as it was until ${fmtWhen(v.replaced_at)}.`)
            }}
          >
            Restore
          </Busy>
        </div>
      ))}
    </div>
  )
}

export function Editor({ api, base, open, onBack, onSaved }: {
  api: Api
  base: string
  open: Open
  onBack: () => void
  onSaved: Done
}) {
  const [text, setText] = useState(open.text)
  const [levels, setLevels] = useState<Record<string, string>>({})
  const [approve, setApprove] = useState<string[] | null>(null) // the chosen set; null until the owner changes it
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [general, setGeneral] = useState('')
  const [asked, setAsked] = useState<string[]>([]) // skills the profile does not have, once the check named them
  const [checked, setChecked] = useState<ProfileCheck | null>(null)
  const [waiting, setWaiting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState('')
  const latest = useRef(0)
  const results = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const first = checked !== null
  useEffect(() => {
    if (first) results.current?.scrollIntoView({ block: 'start' }) // the answer is below a tall box: go to it
  }, [first])

  const adding = open.name === undefined && open.section in ADD
  const kind = ADD[open.section]?.kind
  const title = adding ? ADD[open.section].label : `Edit ${open.name ?? (open.section || 'name and contact')}`
  const edit = (skills: Record<string, string>, approved: string[] | null): ProfileEdit => ({
    section: open.section, name: open.name ?? null, text, skills, approve: approved, base
  })
  const noted = general.trim() !== '' || Object.values(notes).some((n) => n.trim())
  const set = checked?.lines.filter((l) => l.printed) ?? []
  const oldLines = checked?.old_lines ?? []
  const differs = set.length !== oldLines.length || set.some((l) => !oldLines.some((o) => o.line === l.line))

  /** Ask the Python side what these choices would do. Only the newest answer is shown. */
  const check = async (skills = levels, approved = approve) => {
    const mine = ++latest.current
    setWaiting(true)
    try {
      const c = await api.checkProfile(edit(skills, approved))
      if (mine !== latest.current) return
      setChecked(c)
      setAsked((a) => [...new Set([...a, ...c.new_skills])])
      setError(null)
    } catch (e) {
      if (mine === latest.current) setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (mine === latest.current) setWaiting(false)
    }
  }
  const change = (value: string) => {
    latest.current += 1 // an answer still on its way is about the old text
    setText(value)
    setChecked(null)
    setWaiting(false)
    setAsked([])
    setLevels({})
    setApprove(null)
    setNotes({})
    setGeneral('')
    setCopied('')
  }
  const copy = async (what: string, value: string) => {
    await navigator.clipboard.writeText(value)
    setCopied(what)
  }
  const choose = (points: string[]) => {
    setApprove(points)
    void check(levels, points)
  }
  const askChat = async () => {
    // Nothing pasted yet: the chat may not have seen this entry, so the message starts with the whole prompt.
    const start = kind && open.name && text === open.text ? `${(await api.profilePrompt(kind, open.name)).text}\n` : ''
    await copy('notes', start + changeRequest(checked!, notes, general))
  }
  const save = async (choice: Partial<ProfileEdit>) => {
    const r = await api.saveProfile({ ...edit(levels, approve), ...choice })
    if (!r.ok) return setChecked(r)
    onSaved(savedMessage(open.section, r), r.version)
  }
  const back = () => {
    const untouched = text === open.text && approve === null && !noted
    if (untouched || window.confirm('Leave without saving? Your changes here will be lost.')) onBack()
  }

  return (
    <section className="profile-edit">
      <header className="screen-head">
        <h1>{title}</h1>
        <button onClick={back}>Back</button>
      </header>
      {kind && (
        <div className="batch">
          <p>
            {!adding && 'To update this from a chat: '}
            {adding ? 'Copy' : 'copy'} the prompt into the chat that knows the {kind === 'certification' ? 'certificate' : kind}, then paste its answer {adding ? 'below' : 'over the text below'}.
            {!adding && ' The prompt includes this entry as it is saved. You can also edit the text by hand, or press Check to see its lines.'}
          </p>
          <Busy
            onClick={async () => {
              await copy('prompt', (await api.profilePrompt(kind, open.name)).text)
              box.current?.select() // so that pasting the answer replaces the old text
            }}
          >
            Copy prompt
          </Busy>
          {copied === 'prompt' && <span className="muted small"> Copied.{!adding && ' The text below is selected: paste the answer and it is replaced.'}</span>}
        </div>
      )}
      <textarea
        ref={box}
        className="mono profile-text"
        aria-label="Profile text"
        placeholder={adding ? "Paste the chat's answer here" : undefined}
        spellCheck={false}
        value={text}
        onChange={(e) => change(e.target.value)}
      />
      <div className="actions">
        {!checked && (
          <button className="primary" disabled={waiting || !text.trim()} onClick={() => void check()}>
            {waiting ? 'Checking…' : 'Check'}
          </button>
        )}
      </div>
      <ErrorLine error={error} />
      {checked && (
        <div ref={results}>
          {checked.problems.length > 0 && (
            <div className="batch">
              <h2>{count(checked.problems.length, 'problem')} to fix. Nothing is saved.</h2>
              <ul className="problems">
                {checked.problems.map((p, i) => (
                  <li key={i}>
                    {p.line !== null && (
                      <>
                        <strong>Line {p.line}</strong> <code>{checked.text.split('\n')[p.line - 1]?.slice(0, 120)}</code>
                        <br />
                      </>
                    )}
                    {p.why}
                  </li>
                ))}
              </ul>
              <Busy onClick={() => copy('problems', problemReport(checked.text, checked.problems))}>Copy problems for the chat</Busy>
              {copied === 'problems' && <span className="muted small"> Copied. Paste it into the same chat.</span>}
            </div>
          )}
          {asked.length > 0 && (
            <div className="batch">
              <h2>{count(asked.length, 'skill')} your profile does not have</h2>
              <p className="muted small">
                Strong and Working skills may be claimed. Familiar ones only count for scoring. "Leave out" removes the skill from this entry.
              </p>
              {asked.map((s) => (
                <label key={s} className="profile-row entry">
                  <code>{s}</code>
                  <select
                    value={levels[s] ?? ''}
                    onChange={(e) => {
                      const next = { ...levels, [s]: e.target.value }
                      setLevels(next)
                      void check(next)
                    }}
                  >
                    <option value="" disabled>Choose…</option>
                    {LEVELS.map((l) => <option key={l} value={l}>{l[0].toUpperCase() + l.slice(1)}</option>)}
                    <option value="drop">Leave out</option>
                  </select>
                </label>
              ))}
            </div>
          )}
          {checked.notes.map((n) => <p key={n} className="note">{n}</p>)}
          {checked.changed && checked.problems.length === 0 && (
            <div className="batch">
              <h2>{adding ? 'What you are adding' : 'What is new'}</h2>
              {checked.changes.length === 0 && <p className="muted">No new facts. Only the lines change.</p>}
              {checked.changes.map((c, i) => (
                <div key={i} className="change">
                  {c.where && <strong>{c.where}</strong>}
                  {c.before && <div><span className="muted">Before</span> <span>{c.before}</span></div>}
                  <div><span className="muted">{c.before ? 'After' : 'New'}</span> <span>{c.after || 'Removed'}</span></div>
                </div>
              ))}
            </div>
          )}
          {differs && oldLines.length > 0 && checked.lines.length > 0 && (
            <div className="batch">
              <h2>Your lines today ({oldLines.length})</h2>
              {oldLines.map((o) => <div key={o.point} className="set-line">{o.line.replaceAll('**', '')}</div>)}
            </div>
          )}
          {checked.lines.length > 0 && (
            <LineSet
              checked={checked}
              title={set.some((l) => l.fresh) && !adding ? 'Rewritten lines' : 'Résumé lines'}
              job={open.section === 'Experience'}
              waiting={waiting}
              choose={choose}
              notes={notes}
              setNotes={setNotes}
            >
              <label className="notes">
                <span className="muted small">Anything else to change in these lines?</span>
                <textarea rows={2} value={general} onChange={(e) => setGeneral(e.target.value)} />
              </label>
              <Busy disabled={!noted && checked.blocked.length === 0} onClick={askChat}>
                {noted || checked.blocked.length === 0 ? 'Copy my notes for the chat' : 'Copy a request to fix this'}
              </Busy>
              {copied === 'notes' && <span className="muted small"> Copied. Paste it into the same chat, then paste its new answer into the box at the top.</span>}
            </LineSet>
          )}
          {checked.problems.length === 0 && asked.every((s) => levels[s]) && (
            <div className="actions">
              {checked.lines.length > 0 && differs ? (
                <>
                  <Busy kind="primary" disabled={waiting || checked.blocked.length > 0} onClick={() => save({ approve: set.map((l) => l.point) })}>
                    {set.length > 0 ? 'Save with these lines' : 'Save with no lines'}
                  </Busy>
                  {oldLines.length > 0 && text !== open.text && (
                    <Busy disabled={waiting} onClick={() => save({ approve: null, keep_old: true })}>Save the facts, keep my old lines</Busy>
                  )}
                  {oldLines.length === 0 && set.length > 0 && (
                    <Busy disabled={waiting} onClick={() => save({ approve: [] })}>Save the facts, print no lines yet</Busy>
                  )}
                </>
              ) : (
                checked.ok && checked.changed && (
                  <Busy kind="primary" disabled={waiting} onClick={() => save(checked.lines.length > 0 ? { approve: set.map((l) => l.point) } : {})}>Save</Busy>
                )
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}

/** The lines of the text: the set that will be printed, what it leaves untold, and the lines kept but not printed. */
function LineSet({ checked, title, job, waiting, choose, notes, setNotes, children }: {
  checked: ProfileCheck
  title: string
  job: boolean
  waiting: boolean
  choose: (points: string[]) => void
  notes: Record<string, string>
  setNotes: (notes: Record<string, string>) => void
  children: ReactNode
}) {
  const set = checked.lines.filter((l) => l.printed)
  const rest = checked.lines.filter((l) => !l.printed)
  const points = set.map((l) => l.point)
  const words = (l: ProfileLine) => (
    <div>
      {l.fresh && <strong>New: </strong>}
      {l.line.replaceAll('**', '')}
      <span className="muted small">Tells: {[l.point, ...l.covers].join(', ')}</span>
      {l.problems.map((x) => <span key={x} className="error small">Can't be used: {x}</span>)}
      {l.warnings.map((x) => <span key={x} className="warn small">Check: {x}</span>)}
    </div>
  )
  return (
    <div className="batch">
      <h2>{title} ({set.length} of {checked.max_lines})</h2>
      <p className="muted small">
        {job ? 'All of these print on every résumé.' : 'A résumé prints 2 to 4 of these, chosen for the job.'} Save a line only if it is true and you can explain it in an interview.
      </p>
      {set.map((l) => (
        <div key={l.point} className="set-line">
          {words(l)}
          <div className="buttons">
            {notes[l.point] === undefined && <button onClick={() => setNotes({ ...notes, [l.point]: '' })}>Suggest a change</button>}
            <button disabled={waiting} onClick={() => choose(points.filter((p) => p !== l.point))}>Leave out</button>
          </div>
          {notes[l.point] !== undefined && (
            <input
              autoFocus
              aria-label={`Change to ${l.point}`}
              placeholder="What should change? For example: too technical, mention Rust"
              value={notes[l.point]}
              onChange={(e) => setNotes({ ...notes, [l.point]: e.target.value })}
            />
          )}
        </div>
      ))}
      {checked.uncovered.length > 0 && <p className="set-line"><span><strong>Not in any line:</strong> {checked.uncovered.join(', ')}</span></p>}
      {checked.blocked.filter((b) => !set.some((l) => b.startsWith(`${l.point}: `))).map((b) => <p key={b} className="error">{b}</p>)}
      {rest.length > 0 && (
        <details>
          <summary>{count(rest.length, 'line')} kept but not printed</summary>
          {rest.map((l) => (
            <div key={l.point} className="set-line">
              {words(l)}
              <div className="buttons">
                <button disabled={waiting || l.problems.length > 0} onClick={() => choose([...points, l.point])}>Put in</button>
              </div>
            </div>
          ))}
        </details>
      )}
      {children}
    </div>
  )
}
