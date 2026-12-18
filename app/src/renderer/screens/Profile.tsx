// Profile: what every résumé and score is built from. One entry or section at a time: copy a prompt, paste the chat's
// answer, read what would change, approve each new line, save. The Python side checks everything and keeps the old
// file; this screen only shows its answer.

import { useEffect, useRef, useState } from 'react'
import type { Api, ProfileCheck, ProfileEdit, ProfileProblem, ProfileSection, PromptKind } from '../api'
import { Busy, ErrorLine, fmtWhen, useLoad } from '../ui'
import type { ScreenProps } from './index'

type Open = { section: string; name?: string; text: string }
type Done = (message: string, skillsChanged: boolean, undo?: string | null) => void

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

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function ProfileScreen({ api }: ScreenProps) {
  const profile = useLoad(() => api.profile(), [])
  const [open, setOpen] = useState<Open | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const [said, setSaid] = useState<{ text: string; undo?: string | null } | null>(null)
  const p = profile.data

  const done: Done = (message, skillsChanged, undo) => {
    const more = ' Your skills changed: job scores still use the old ones until the next scoring run.'
    setSaid({ text: skillsChanged ? message + more : message, undo })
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
    <section>
      <header className="screen-head">
        <h1>Profile</h1>
        <div>
          {p?.updated && <span className="muted small">Updated {p.updated} </span>}
          <button onClick={() => setShowHistory(!showHistory)}>{showHistory ? 'Close history' : 'History'}</button>
        </div>
      </header>
      {said && (
        <div className="note said profile-row">
          <span>{said.text}</span>
          {said.undo && p && (
            <Busy
              disabled={profile.loading} // until then the screen still holds the file from before the save
              onClick={async () => {
                const r = await api.restoreProfile(said.undo!, p.hash)
                done('Undone. The profile is as it was before.', r.skills_changed)
              }}
            >
              Undo
            </Busy>
          )}
        </div>
      )}
      <ErrorLine error={profile.error} />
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
    const r = await api.saveProfile({ section: s.section, name, text: '', skills: {}, approve: [], base })
    if (!r.ok) throw new Error(r.problems.map((x) => x.why).join('; '))
    onRemoved(`Removed ${name}.`, r.skills_changed, r.version)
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
              const r = await api.restoreProfile(v.version, base)
              onRestored(`Restored the profile as it was until ${fmtWhen(v.replaced_at)}.`, r.skills_changed)
            }}
          >
            Restore
          </Busy>
        </div>
      ))}
    </div>
  )
}

function Editor({ api, base, open, onBack, onSaved }: {
  api: Api
  base: string
  open: Open
  onBack: () => void
  onSaved: Done
}) {
  const [text, setText] = useState(open.text)
  const [levels, setLevels] = useState<Record<string, string>>({})
  const [approve, setApprove] = useState<string[]>([])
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
  const edit = (skills: Record<string, string>, approved: string[]): ProfileEdit => ({
    section: open.section, name: open.name ?? null, text, skills, approve: approved, base
  })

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
    setApprove([])
  }
  const copy = async (what: string, value: string) => {
    await navigator.clipboard.writeText(value)
    setCopied(what)
  }
  const save = async () => {
    const r = await api.saveProfile(edit(levels, approve))
    if (!r.ok) return setChecked(r)
    const what = open.name ?? (open.section || 'Name and contact')
    onSaved(r.saved ? `Saved ${what}.` : `Nothing to save: ${what} is unchanged.`, r.skills_changed, r.version)
  }
  const back = () => {
    if (text === open.text || window.confirm('Leave without saving? Your text here will be lost.')) onBack()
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
            {!adding && ' The prompt includes this entry as it is saved. You can also edit the text by hand.'}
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
          {checked.new_lines.length > 0 && (
            <div className="batch">
              <h2>{count(checked.new_lines.length, 'résumé line')} not approved yet</h2>
              <p className="muted small">Approve a line only if it is true and you can explain it in an interview. A line you don't approve is kept but never printed.</p>
              {checked.new_lines.map((n) => (
                <label key={n.point} className="new-line">
                  <input
                    type="checkbox"
                    checked={approve.includes(n.point)}
                    disabled={n.problems.length > 0 && !approve.includes(n.point)}
                    onChange={(e) => {
                      const next = e.target.checked ? [...approve, n.point] : approve.filter((x) => x !== n.point)
                      setApprove(next)
                      void check(levels, next)
                    }}
                  />
                  <span>
                    {n.fresh && open.name !== undefined && <strong>New: </strong>}
                    {n.line}
                    {n.problems.map((x) => <span key={x} className="error small">Can't be approved: {x}</span>)}
                    {n.warnings.map((x) => <span key={x} className="warn small">Style: {x}</span>)}
                  </span>
                </label>
              ))}
            </div>
          )}
          {checked.notes.map((n) => <p key={n} className="note">{n}</p>)}
          {checked.ok && (
            <div className="batch">
              <h2>What changes</h2>
              {checked.changes.length === 0 && <p className="muted">Nothing.</p>}
              {checked.changes.map((c, i) => (
                <div key={i} className="change">
                  {c.where && <strong>{c.where}</strong>}
                  {c.before && <div><span className="muted">Before</span> <span>{c.before}</span></div>}
                  <div><span className="muted">{c.before ? 'After' : 'New'}</span> <span>{c.after || 'Removed'}</span></div>
                </div>
              ))}
            </div>
          )}
          {checked.ok && checked.changes.length > 0 && (
            <div className="actions">
              <Busy kind="primary" disabled={waiting} onClick={save}>Save</Busy>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
