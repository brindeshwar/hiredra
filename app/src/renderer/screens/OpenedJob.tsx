// The opened job (decisions #83, #84): the score out of 2, Apply on company site, Mark applied, Skip, and five tabs.
// The job description opens first, set out by code. A job without its résumé and letter gets them made now; the
// tabs that need them say so until they are ready.

import { useEffect, useState } from 'react'
import type { Api, JobDetail, ResumeLine, Run } from '../api'
import { formatJd } from '../jd'
import { Busy, ErrorLine, Stars, useLoad } from '../ui'

const TABS = ['Job description', 'Why it fits', 'Résumé', 'Letter', 'Answers'] as const
type Tab = (typeof TABS)[number]
const READY = new Set(['tailored', 'queued', 'applied', 'outcome'])

/** The score out of the best possible, four decimals each: 1.9918 / 2.0000. */
export const outOfTwo = (score: number | null) => (score === null || score === undefined ? '-' : `${score.toFixed(4)} / 2.0000`)

const copy = (text: string) => navigator.clipboard.writeText(text)

export function Description({ text }: { text: string | null }) {
  const blocks = formatJd(text)
  if (blocks.length === 0) return <p className="muted">This job came without a description.</p>
  return (
    <div className="jd">
      {blocks.map((b, i) =>
        b.kind === 'h' ? <h3 key={i}>{b.text}</h3>
        : b.kind === 'p' ? <p key={i}>{b.text}</p>
        : <ul key={i}>{b.items.map((t, k) => <li key={k}>{t}</li>)}</ul>
      )}
    </div>
  )
}

function WhyItFits({ api, jobKey }: { api: Api; jobKey: string }) {
  const why = useLoad(() => api.why(jobKey), [jobKey])
  if (!why.data) return <ErrorLine error={why.error} />
  return <ul className="why">{why.data.lines.map((l) => <li key={l}>{l}</li>)}</ul>
}

function Making() {
  return (
    <p className="making">
      <span className="spinner" /> Making the résumé and letter. This takes about a minute.
    </p>
  )
}

function Resume({ api, jobKey }: { api: Api; jobKey: string }) {
  const thumb = useLoad(() => api.thumbnail(jobKey), [jobKey])
  const [lines, setLines] = useState<ResumeLine[] | null>(null)
  const [marked, setMarked] = useState<Set<string>>(new Set())
  return (
    <div className="resume-tab">
      {thumb.data ? (
        <img className="thumb" src={`data:image/png;base64,${thumb.data.png}`} alt="The résumé's first page" />
      ) : (
        <ErrorLine error={thumb.error} />
      )}
      <div className="file-buttons">
        <Busy onClick={() => api.openPacketFile(jobKey, 'cv.docx')}>Word</Busy>
        <Busy onClick={() => api.openPacketFile(jobKey, 'cv.pdf')}>PDF</Busy>
        {lines === null && <Busy onClick={() => api.resumeLines(jobKey).then(setLines)}>A line looks wrong</Busy>}
      </div>
      {lines && (
        <>
          <p className="muted small">Mark the line. It waits in Profile, where you can fix it; this résumé stays as it is.</p>
          <ul className="lines">
            {lines.map((l) => {
              const id = `${l.entry}:${l.point}:${l.text}`
              return (
                <li key={id}>
                  <span>{l.text}</span>
                  {marked.has(id) ? (
                    <span className="muted small">Marked</span>
                  ) : (
                    <Busy onClick={() => api.wrongLine(jobKey, l).then(() => setMarked(new Set(marked).add(id)))}>Mark</Busy>
                  )}
                </li>
              )
            })}
          </ul>
        </>
      )}
    </div>
  )
}

function Letter({ api, jobKey }: { api: Api; jobKey: string }) {
  const letter = useLoad(() => api.letter(jobKey), [jobKey])
  const [draft, setDraft] = useState<string | null>(null)
  const [said, setSaid] = useState<string | null>(null)
  if (!letter.data) {
    return (
      <>
        <ErrorLine error={letter.error} />
        <div className="file-buttons">
          <Busy onClick={() => api.openPacketFile(jobKey, 'cover.pdf')}>PDF</Busy>
        </div>
      </>
    )
  }
  const l = letter.data
  const whole = `${l.greeting}\n\n${l.text}\n\n${l.closing}\n${l.name}`
  return (
    <div className="letter-tab">
      {draft === null ? (
        <div className="letter">
          {l.text.split('\n\n').map((p, i) => <p key={i}>{p}</p>)}
        </div>
      ) : (
        <textarea className="letter-edit" value={draft} onChange={(e) => setDraft(e.target.value)} />
      )}
      <div className="file-buttons">
        {draft === null ? (
          <>
            <Busy onClick={() => copy(whole).then(() => setSaid('Copied.'))}>Copy</Busy>
            <Busy onClick={() => api.openPacketFile(jobKey, 'cover.pdf')}>PDF</Busy>
            <button onClick={() => { setDraft(l.text); setSaid(null) }}>Edit</button>
          </>
        ) : (
          <>
            <Busy kind="primary" onClick={() => api.saveLetter(jobKey, draft).then((r) => {
              setDraft(null)
              setSaid(r.pdf ? 'Saved, and the PDF is made again.' : `Saved. The PDF could not be made: ${r.note ?? ''}`)
              letter.reload()
            })}>Save</Busy>
            <button onClick={() => setDraft(null)}>Cancel</button>
          </>
        )}
        {said && <span className="muted small">{said}</span>}
      </div>
      {l.edited && draft === null && <p className="muted small">You edited this letter.</p>}
    </div>
  )
}

export function Answers({ api, jobKey }: { api: Api; jobKey: string }) {
  const answers = useLoad(() => api.answers(jobKey), [jobKey])
  const [scan, setScan] = useState<Run | null>(null)
  useEffect(() => {
    if (scan?.state !== 'running') return
    const t = setTimeout(() => {
      api.run(scan.id).then((r) => {
        setScan(r)
        if (r.state !== 'running') answers.reload()
      }).catch(() => {})
    }, 2000)
    return () => clearTimeout(t)
  }, [api, scan, answers])
  if (!answers.data) {
    const why = scan?.state === 'failed' ? scan.log.filter((l) => l.trim()).at(-1) : null
    return (
      <div>
        <p className="muted">
          {scan?.state === 'running' ? 'Reading the form…' : 'The form has not been read yet. Greenhouse and Lever forms can be read here; other sites cannot.'}
        </p>
        {why && <p className="error">The form could not be read: {why}</p>}
        {scan?.state !== 'running' && (
          <Busy onClick={() => api.readForm(jobKey).then(setScan)}>{why ? 'Try again' : 'Read the form'}</Busy>
        )}
      </div>
    )
  }
  const fields = answers.data.fields ?? []
  const mine = fields.filter((f) => f.class === 'PAUSE')
  return (
    <div>
      {fields.filter((f) => f.class !== 'PAUSE').map((f) => (
        <div key={f.label} className="answer">
          <div className="answer-label">{f.label}</div>
          <div className="answer-value">{f.value ?? '-'}</div>
          {f.value && <button onClick={() => void copy(f.value!)}>Copy</button>}
        </div>
      ))}
      {mine.length > 0 && (
        <>
          <h3>You answer these</h3>
          <ul>{mine.map((f) => <li key={f.label}>{f.label}</li>)}</ul>
        </>
      )}
    </div>
  )
}

function Decision({ api, job, onDone }: { api: Api; job: JobDetail; onDone: () => void }) {
  const [asking, setAsking] = useState<'applied' | 'skipped' | null>(null)
  const [words, setWords] = useState('')
  if (job.status === 'applied' || job.status === 'outcome') return <p className="decided">You applied.</p>
  if (job.status === 'dropped') {
    const skipped = (job.status_detail ?? '').startsWith('gate: skipped')
    return (
      <p className="decided">
        {skipped ? 'You skipped this job.' : 'This job is closed.'}{' '}
        {skipped && <Busy onClick={() => api.bringBack(job.job_id).then(onDone)}>Bring back</Busy>}
      </p>
    )
  }
  const url = job.apply_url || job.url
  return (
    <div>
      <div className="actions">
        {url && <button className="primary" onClick={() => void api.openExternal(url)}>Apply on company site</button>}
        <button onClick={() => { setAsking('applied'); setWords('') }}>Mark applied</button>
        <button onClick={() => { setAsking('skipped'); setWords('') }}>Skip</button>
      </div>
      {asking && (
        <div className="ask">
          <input
            autoFocus
            placeholder={asking === 'applied' ? 'What the site showed, e.g. thank-you page, got the email' : 'Why, if you like'}
            value={words}
            onChange={(e) => setWords(e.target.value)}
          />
          <Busy kind="primary" disabled={asking === 'applied' && words.trim().length < 3}
            onClick={() => api.decide(job.job_id, asking, words).then(onDone)}>
            {asking === 'applied' ? 'Mark applied' : 'Skip'}
          </Busy>
          <button onClick={() => setAsking(null)}>Cancel</button>
        </div>
      )}
    </div>
  )
}

export function OpenedJob({ api, jobKey, onClose, onChanged }: {
  api: Api
  jobKey: string
  onClose: () => void
  onChanged: () => void
}) {
  const job = useLoad(() => api.job(jobKey), [jobKey])
  const [tab, setTab] = useState<Tab>('Job description')
  useEffect(() => {
    api.openJob(jobKey).catch(() => {})
  }, [api, jobKey])
  const [openedAt] = useState(() => new Date().toISOString())
  const [failed, setFailed] = useState(false)
  const ready = job.data ? READY.has(job.data.status) : false
  const making = job.data?.status === 'scored' && !failed
  useEffect(() => {
    if (!making) return
    const t = setInterval(() => {
      job.reload()
      // a packet that could not be made leaves a note: stop waiting for it
      api.events(jobKey).then((events) => {
        if (events.some((e) => e.at >= openedAt && (e.detail ?? '').startsWith('packet: not made'))) setFailed(true)
      }).catch(() => {})
    }, 4000)
    return () => clearInterval(t)
  }, [making, job, api, jobKey, openedAt])

  if (!job.data) {
    return (
      <aside className="opened">
        <ErrorLine error={job.error} />
      </aside>
    )
  }
  const j = job.data
  const needsPacket = tab === 'Résumé' || tab === 'Letter'
  return (
    <aside className="opened">
      <header className="opened-head">
        <div>
          <h2>{j.title}</h2>
          <p className="muted">{[j.company, j.location].filter(Boolean).join(' · ')}</p>
        </div>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
      </header>
      <p className="score">
        <Stars n={j.stars} /> {outOfTwo(j.score)}
      </p>
      <Decision api={api} job={j} onDone={() => { job.reload(); onChanged() }} />
      <div className="tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" className={t === tab ? 'tab active' : 'tab'} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      <div className="tab-body">
        {tab === 'Job description' && <Description text={j.description} />}
        {tab === 'Why it fits' && <WhyItFits api={api} jobKey={jobKey} />}
        {needsPacket && !ready && (making ? <Making /> : (
          <p className="muted">{failed ? 'The résumé and letter could not be made. The Run page shows why.' : 'This job has no résumé and letter.'}</p>
        ))}
        {tab === 'Résumé' && ready && <Resume api={api} jobKey={jobKey} />}
        {tab === 'Letter' && ready && <Letter api={api} jobKey={jobKey} />}
        {tab === 'Answers' && <Answers api={api} jobKey={jobKey} />}
      </div>
    </aside>
  )
}
