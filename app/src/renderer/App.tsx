// The shell: the logo, the menu built from the screen registry, the sidecar's state, and the current screen.

import { useEffect, useMemo, useState } from 'react'
import { makeApi } from './api'
import { Brand } from './Brand'
import { SCREENS } from './screens'

export function App() {
  const api = useMemo(() => makeApi(window.hiredra), [])
  const [screen, setScreen] = useState<{ id: string; arg?: string }>({ id: SCREENS[0].id })
  const [sidecar, setSidecar] = useState<{ state: string; detail: string }>({ state: 'starting', detail: '' })
  const [opening, setOpening] = useState(true)

  useEffect(() => {
    window.hiredra.sidecarStatus().then(setSidecar).catch(() => {})
    return window.hiredra.onSidecarStatus(setSidecar)
  }, [])

  const current = SCREENS.find((s) => s.id === screen.id) ?? SCREENS[0]
  const Screen = current.component
  const go = (id: string, arg?: string) => setScreen({ id, arg })

  return (
    <div className="app">
      <header className="top">
        <Brand started={sidecar.state !== 'starting'} onDone={() => setOpening(false)} />
        <nav className="menu" inert={opening}>
          {SCREENS.map((s) => (
            <button key={s.id} className="nav" aria-current={s.id === current.id ? 'page' : undefined} onClick={() => go(s.id)} title={s.hint}>
              {s.title}
            </button>
          ))}
          <span className={`sidecar ${sidecar.state}`} title={sidecar.detail}>
            {sidecar.state === 'ready' ? 'Prepares only. You submit.' : `Service ${sidecar.state}`}
          </span>
        </nav>
      </header>
      <main className="content" inert={opening}>
        {sidecar.state === 'ready' ? (
          <Screen key={`${current.id}:${screen.arg ?? ''}`} api={api} go={go} arg={screen.arg} />
        ) : (
          <div className="waiting">
            <h1>{sidecar.state === 'failed' ? 'The Python service did not start' : 'Starting the Python service…'}</h1>
            <p className="muted">{sidecar.detail}</p>
            {sidecar.state === 'failed' && (
              <p>
                Check that Docker (the database) is running and that <code>.venv</code> exists in the repo, then restart
                the app.
              </p>
            )}
          </div>
        )}
      </main>
    </div>
  )
}
