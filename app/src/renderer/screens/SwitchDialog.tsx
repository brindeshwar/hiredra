// The warning before a switch of field (#94, #95, picture 48): the Main fields change while ratings belong to them.
// Download files saves both files first; Continue makes the change; Cancel leaves everything as it was.

import { useState } from 'react'
import type { Api, SwitchWarning } from '../api'

export function SwitchDialog({ api, warning, onContinue, onCancel }: {
  api: Api
  warning: SwitchWarning
  onContinue: () => void
  onCancel: () => void
}) {
  const [saved, setSaved] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { from, to } = warning.switch
  const list = (names: string[]) => names.join(' and ')
  const download = async () => {
    setError(null)
    try {
      const names = [await api.saveFile('settings'), await api.saveFile('score')].filter((n) => n !== null)
      setSaved(names.length ? `Saved ${names.join(' and ')}.` : null)
    } catch (e) {
      setError(`Files not saved: ${e instanceof Error ? e.message : String(e)}`)
    }
  }
  return (
    <div className="dialog-back">
      <div className="dialog" role="alertdialog" aria-modal="true" aria-labelledby="switch-title">
        <h2 id="switch-title">This changes your main field</h2>
        <p>
          Your main {from.length > 1 ? 'fields are' : 'field is'} {list(from)}. After this change: {list(to)}.
        </p>
        <p>Your score weights and star lines go back to the starting numbers. Rate jobs again to set them. Your ratings are kept.</p>
        <p>Download your settings and score files first to keep a copy.</p>
        {saved && <p className="muted small" role="status">{saved}</p>}
        {error && <p className="error">{error}</p>}
        <div className="acts">
          <button className="primary" onClick={() => void download()}>Download files</button>
          <button onClick={onContinue}>Continue</button>
          <button onClick={onCancel} autoFocus>Cancel</button>
        </div>
      </div>
    </div>
  )
}
