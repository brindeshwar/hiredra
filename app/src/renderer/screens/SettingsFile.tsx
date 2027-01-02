// Settings, Settings file (pictures 46 and 47; decision #94): the settings file as it is, one Download button for
// either file, and one Upload box that checks the file is the kind chosen. A wrong file changes nothing.

import { useEffect, useRef, useState } from 'react'
import type { Api, FileKind, SwitchWarning } from '../api'
import { ErrorLine } from '../ui'
import { SwitchDialog } from './SwitchDialog'

const KINDS: { kind: FileKind; name: string; about: string }[] = [
  { kind: 'settings', name: 'Settings file', about: 'every setting on these pages' },
  { kind: 'score', name: 'Score file', about: 'your ratings, weights and star lines' }
]

export function SettingsFile({ api }: { api: Api }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const [menu, setMenu] = useState(false)
  const [uploading, setUploading] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  const load = () => api.settingsFile().then((f) => setText(f.text), (e: Error) => setError(e.message))
  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api])
  useEffect(() => {
    if (!menu) return
    const away = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setMenu(false)
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [menu])

  const download = async (kind: FileKind) => {
    setMenu(false)
    setDone(null)
    setError(null)
    try {
      const name = await api.saveFile(kind)
      if (name) setDone(`Saved as ${name}.`)
    } catch (e) {
      setError(`Not saved: ${e instanceof Error ? e.message : String(e)}`)
    }
  }

  return (
    <div className="settings-page">
      <h1>Settings file</h1>
      <p className="muted">Keep a copy, move to another computer, or change many settings at once.</p>
      {text === null ? null : text ? (
        <pre className="file-text">{text}</pre>
      ) : (
        <p className="note">Nothing is set yet. The file is written when you change a setting on these pages.</p>
      )}
      <p className="muted small">Score weights and star lines are in the score file.</p>
      <div className="acts file-acts" ref={box}>
        <span className="pop-wrap">
          <button className="primary" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>
            Download ▾
          </button>
          {menu && (
            <div className="pop file-menu" role="menu">
              {KINDS.map((k) => (
                <button key={k.kind} role="menuitem" onClick={() => void download(k.kind)}>
                  <span>{k.name}</span>
                  <span className="muted small">{k.about}</span>
                </button>
              ))}
            </div>
          )}
        </span>
        <button onClick={() => { setUploading(true); setDone(null) }}>Upload</button>
      </div>
      {done && <p className="muted small" role="status">{done}</p>}
      <ErrorLine error={error} />
      {uploading && (
        <UploadDialog
          api={api}
          onDone={(message) => {
            setUploading(false)
            setDone(message)
            void load()
          }}
          onCancel={() => setUploading(false)}
        />
      )}
    </div>
  )
}

function UploadDialog({ api, onDone, onCancel }: { api: Api; onDone: (message: string) => void; onCancel: () => void }) {
  const [file, setFile] = useState<{ name: string; text: string } | null>(null)
  const [kind, setKind] = useState<FileKind>('settings')
  const [error, setError] = useState<string | null>(null)
  const [asking, setAsking] = useState<SwitchWarning | null>(null)

  const browse = async () => {
    setError(null)
    try {
      const got = await api.pickFile()
      if (!got) return
      setFile(got)
      setKind(got.name.toLowerCase().endsWith('.json') ? 'score' : 'settings')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  const send = async (switchOk = false) => {
    if (!file) return
    setError(null)
    try {
      const got = await api.upload(kind, file.text, switchOk)
      if ('switch' in got) setAsking(got)
      else onDone(got.message)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  if (asking) {
    return <SwitchDialog api={api} warning={asking} onContinue={() => { setAsking(null); void send(true) }} onCancel={onCancel} />
  }
  return (
    <div className="dialog-back">
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="upload-title">
        <h2 id="upload-title">Upload a file</h2>
        <label className="small" htmlFor="upload-file">File</label>
        <div className="file-pick">
          <input id="upload-file" readOnly value={file?.name ?? ''} placeholder="No file chosen" />
          <button onClick={() => void browse()}>Browse</button>
        </div>
        <label className="small" htmlFor="upload-kind">What kind of file</label>
        <select id="upload-kind" value={kind} onChange={(e) => { setKind(e.target.value as FileKind); setError(null) }}>
          {KINDS.map((k) => (
            <option key={k.kind} value={k.kind}>{k.name}</option>
          ))}
        </select>
        {error && <p className="error">{error}</p>}
        <div className="acts">
          <button className="primary" disabled={!file} onClick={() => void send()}>Upload</button>
          <button onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </div>
  )
}
