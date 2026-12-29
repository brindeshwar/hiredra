// The opened application (decision #85): the tracker, which cannot be clicked; Update status, + Round and + Note; and
// the tabs What you sent, Job, Rounds, Contact and Notes. Every update is entered by hand in version 1.

import { useEffect, useRef, useState } from 'react'
import type { Api, Application, Step, UpdateKind } from '../api'
import { Busy, dayText, ErrorLine, useLoad } from '../ui'
import { Answers, Description } from './OpenedJob'

const TABS = ['What you sent', 'Job', 'Rounds', 'Contact', 'Notes'] as const
type Tab = (typeof TABS)[number]

/** The computer's own day as YYYY-MM-DD, for a date field. */
export function today(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const MENU: { kind: UpdateKind | 'round'; label: string; bad?: boolean }[] = [
  { kind: 'replied', label: 'They replied' },
  { kind: 'round', label: 'Interview set' },
  { kind: 'passed', label: 'Passed this round' },
  { kind: 'offer', label: 'Got an offer' },
  { kind: 'hired', label: 'Hired' },
  { kind: 'rejected', label: 'Rejected', bad: true },
  { kind: 'no_answer', label: 'No answer' },
  { kind: 'withdrew', label: 'I withdrew' }
]

function Tracker({ steps }: { steps: Step[] }) {
  return (
    <ol className="tracker" aria-label="Where this application is">
      {steps.map((s, i) => (
        <li key={`${s.label}-${i}`} className={s.state}>
          <span className="mark" aria-hidden="true">{s.state === 'done' ? '✓' : s.state === 'ended' ? '×' : ''}</span>
          <span className="step-label">{s.label}</span>
          <span className="step-day">{s.day ? dayText(s.day) : s.state === 'next' ? 'next' : ''}</span>
        </li>
      ))}
    </ol>
  )
}

function StatusMenu({ app, onPick }: { app: Application; onPick: (kind: UpdateKind | 'round') => void }) {
  // The menu is placed on the window, not in the panel, so the panel's scrolling never cuts it off.
  const [at, setAt] = useState<{ top: number; left: number } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!at) return
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setAt(null)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setAt(null)
    const moved = () => setAt(null)
    document.addEventListener('mousedown', away)
    document.addEventListener('keydown', esc)
    document.addEventListener('scroll', moved, true)
    return () => {
      document.removeEventListener('mousedown', away)
      document.removeEventListener('keydown', esc)
      document.removeEventListener('scroll', moved, true)
    }
  }, [at])
  return (
    <div className="pop-wrap" ref={box}>
      <button className="primary" aria-expanded={at !== null} aria-haspopup="menu" onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect()
        setAt(at ? null : { top: r.bottom + 4, left: r.left })
      }}>Update status ▾</button>
      {at && (
        <div className="pop menu-pop" role="menu" style={at}>
          {MENU.map((m, i) => (
            <button
              key={m.kind}
              role="menuitem"
              className={`${m.bad ? 'bad' : ''}${i === 5 ? ' split-above' : ''}`}
              disabled={m.kind === 'passed' && !app.can_pass}
              onClick={() => {
                setAt(null)
                onPick(m.kind)
              }}
            >
              {m.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function WhatYouSent({ api, jobKey }: { api: Api; jobKey: string }) {
  const packet = useLoad(() => api.packet(jobKey), [jobKey])
  const thumb = useLoad(() => api.thumbnail(jobKey), [jobKey])
  const answers = useLoad(() => api.answers(jobKey), [jobKey])
  const [showAnswers, setShowAnswers] = useState(false)
  const [said, setSaid] = useState<string | null>(null)
  const files = new Set(packet.data?.files ?? [])
  if (packet.data && !files.has('cv.pdf') && !files.has('cv.docx')) return <p className="muted">No résumé was made for this job.</p>
  if (!packet.data) return <ErrorLine error={packet.error} />
  const count = answers.data?.fields?.filter((f) => f.class !== 'PAUSE').length ?? 0
  const copyLetter = () =>
    api.letter(jobKey).then((l) => navigator.clipboard.writeText(`${l.greeting}\n\n${l.text}\n\n${l.closing}\n${l.name}`)).then(() => setSaid('Letter copied.'))
  return (
    <div className="sent">
      {thumb.data && <img className="thumb small-thumb" src={`data:image/png;base64,${thumb.data.png}`} alt="The résumé's first page" />}
      <div className="sent-rows">
        <div className="sent-row">
          <span>Résumé</span>
          <span className="buttons">
            <Busy onClick={() => api.openPacketFile(jobKey, 'cv.docx')}>Word</Busy>
            <Busy onClick={() => api.openPacketFile(jobKey, 'cv.pdf')}>PDF</Busy>
          </span>
        </div>
        {(files.has('cover.pdf') || files.has('cover.docx')) && (
          <div className="sent-row">
            <span>Cover letter</span>
            <span className="buttons">
              <Busy onClick={copyLetter}>Copy</Busy>
              <Busy onClick={() => api.openPacketFile(jobKey, 'cover.pdf')}>PDF</Busy>
            </span>
          </div>
        )}
        {answers.data && (
          <div className="sent-row">
            <span>Form answers ({count})</span>
            <button onClick={() => setShowAnswers(!showAnswers)}>{showAnswers ? 'Hide' : 'Show'}</button>
          </div>
        )}
        {said && <p className="muted small">{said}</p>}
      </div>
      {showAnswers && <div className="sent-answers"><Answers api={api} jobKey={jobKey} /></div>}
    </div>
  )
}

function RoundForm({ onSave, onCancel }: { onSave: (what: string, day: string) => Promise<unknown>; onCancel: () => void }) {
  const [what, setWhat] = useState('')
  const [day, setDay] = useState(today())
  return (
    <div className="inline-form">
      <input autoFocus placeholder="What it is, e.g. system design, 45 min" value={what} onChange={(e) => setWhat(e.target.value)} />
      <input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label="Day of the round" />
      <Busy kind="primary" disabled={!day} onClick={() => onSave(what, day)}>Save round</Busy>
      <button onClick={onCancel}>Cancel</button>
    </div>
  )
}

function Rounds({ api, app, adding, setAdding, act }: {
  app: Application
  adding: boolean
  setAdding: (b: boolean) => void
  act: (p: Promise<Application>) => Promise<unknown>
  api: Api
}) {
  return (
    <div>
      <ul className="history">
        {app.history.map((h, i) => {
          const [head, ...rest] = h.text.split(': ')
          return (
            <li key={`${h.id ?? 'applied'}-${i}`}>
              <span className="muted">{dayText(h.day)}</span>
              <span>{h.text.startsWith('Round') && rest.length ? <><b>{head}:</b> {rest.join(': ')}</> : h.text}</span>
              <span className="right">
                {h.result && <span className={h.result === 'passed' ? 'passed' : 'muted'}>{h.result}</span>}
                {h.id !== null && h.id === app.last_update && <TakeBack api={api} app={app} id={h.id} act={act} />}
              </span>
            </li>
          )
        })}
      </ul>
      {!adding && <button onClick={() => setAdding(true)}>+ Add a round</button>}
    </div>
  )
}

function TakeBack({ api, app, id, act }: {
  api: Api
  app: Application
  id: number
  act: (p: Promise<Application>) => Promise<unknown>
}) {
  return <button className="link small take-back" onClick={() => void act(api.takeBack(app.job_id, id))}>Take back</button>
}

function Contacts({ api, app, act }: { api: Api; app: Application; act: (p: Promise<Application>) => Promise<unknown> }) {
  const [editing, setEditing] = useState<{ id?: number; name: string; about: string; link: string } | null>(null)
  return (
    <div className="contacts">
      <h3>From the job posting</h3>
      {app.from_posting.length ? (
        <ul className="found-list">{app.from_posting.map((c) => <li key={c}>{c}</li>)}</ul>
      ) : (
        <p className="muted">The posting names no one.</p>
      )}
      {app.contacts.length > 0 && <h3>Added by you</h3>}
      {app.contacts.map((c) => (
        <div key={c.id} className="sent-row">
          <span>
            <b>{c.name}</b>
            <span className="muted small block">{[c.about, c.link].filter(Boolean).join(' · ')}</span>
          </span>
          <button onClick={() => setEditing({ id: c.id, name: c.name, about: c.about ?? '', link: c.link ?? '' })}>Edit</button>
        </div>
      ))}
      {editing ? (
        <div className="inline-form column">
          <input autoFocus placeholder="Name" value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
          <input placeholder="Who they are, e.g. recruiter, wrote on 15 Dec" value={editing.about}
            onChange={(e) => setEditing({ ...editing, about: e.target.value })} />
          <input placeholder="Link or e-mail" value={editing.link} onChange={(e) => setEditing({ ...editing, link: e.target.value })} />
          <span className="buttons">
            <Busy kind="primary" disabled={!editing.name.trim()}
              onClick={() => act(api.saveContact(app.job_id, editing)).then(() => setEditing(null))}>Save contact</Busy>
            <button onClick={() => setEditing(null)}>Cancel</button>
          </span>
        </div>
      ) : (
        <button onClick={() => setEditing({ name: '', about: '', link: '' })}>+ Add a contact</button>
      )}
      <p className="muted small">Finding the hiring manager automatically comes after version 1.</p>
    </div>
  )
}

function Notes({ api, app, act, focus }: { api: Api; app: Application; act: (p: Promise<Application>) => Promise<unknown>; focus: number }) {
  const [text, setText] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    if (focus) box.current?.focus()
  }, [focus])
  return (
    <div>
      <textarea ref={box} placeholder="A note for this application" value={text} onChange={(e) => setText(e.target.value)} />
      <div className="file-buttons">
        <Busy disabled={!text.trim()} onClick={() => act(api.update(app.job_id, 'note', text)).then(() => setText(''))}>Save note</Busy>
      </div>
      <ul className="note-list">
        {app.notes.map((n, i) => (
          <li key={i}>
            <span className="muted small">{dayText(n.day)}</span>
            <span>{n.text}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export function ApplicationPanel({ api, jobKey, onClose, onChanged }: {
  api: Api
  jobKey: string
  onClose: () => void
  onChanged: () => void
}) {
  const loaded = useLoad(() => api.application(jobKey), [jobKey])
  const job = useLoad(() => api.job(jobKey), [jobKey])
  const [app, setApp] = useState<Application | null>(null)
  const [tab, setTab] = useState<Tab>('What you sent')
  const [adding, setAdding] = useState(false)
  const [noteFocus, setNoteFocus] = useState(0)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (loaded.data) setApp(loaded.data)
  }, [loaded.data])

  const act = (p: Promise<Application>) =>
    p.then((next) => {
      setApp(next)
      setError(null)
      onChanged()
    }, (e: unknown) => setError(e instanceof Error ? e.message : String(e)))

  if (!app) {
    return (
      <aside className="opened">
        <ErrorLine error={loaded.error} />
      </aside>
    )
  }
  const url = job.data?.url ?? null
  const pick = (kind: UpdateKind | 'round') => {
    if (kind === 'round') {
      setTab('Rounds')
      setAdding(true)
    } else void act(api.update(jobKey, kind))
  }
  return (
    <aside className="opened">
      <header className="opened-head">
        <div>
          <h2>{app.title}</h2>
          <p className="muted">
            {[app.company, app.location, `applied ${dayText(app.applied)}`].filter(Boolean).join(' · ')}
            {url && <> · <button className="link" onClick={() => void api.openExternal(url)}>job page ↗</button></>}
          </p>
        </div>
        <button className="close ring" onClick={onClose} aria-label="Close">×</button>
      </header>
      <Tracker steps={app.tracker} />
      <div className="actions">
        <StatusMenu app={app} onPick={pick} />
        <button onClick={() => pick('round')}>+ Round</button>
        <button onClick={() => { setTab('Notes'); setNoteFocus(noteFocus + 1) }}>+ Note</button>
      </div>
      <p className="muted small hint">You update this by hand for now. Updates from your e-mail come after version 1.</p>
      <ErrorLine error={error} />
      <div className="subtabs" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={t === tab} className={t === tab ? 'active' : ''} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      <div className="tab-body">
        {tab === 'What you sent' && <WhatYouSent api={api} jobKey={jobKey} />}
        {tab === 'Job' && (job.data ? <Description text={job.data.description} /> : <ErrorLine error={job.error} />)}
        {tab === 'Rounds' && (
          <>
            {adding && (
              <RoundForm
                onSave={(what, day) => act(api.update(jobKey, 'interview', what, day)).then(() => setAdding(false))}
                onCancel={() => setAdding(false)}
              />
            )}
            <Rounds api={api} app={app} adding={adding} setAdding={setAdding} act={act} />
          </>
        )}
        {tab === 'Contact' && <Contacts api={api} app={app} act={act} />}
        {tab === 'Notes' && <Notes api={api} app={app} act={act} focus={noteFocus} />}
      </div>
    </aside>
  )
}
