// Settings: for now only the look of the app.

import { useState } from 'react'
import { savedTheme, setTheme, THEMES, type Theme } from '../theme'

const NAMES: Record<Theme, string> = { system: 'Same as computer', light: 'Light', dark: 'Dark' }

export function SettingsScreen() {
  const [theme, setChosen] = useState(savedTheme)
  return (
    <div>
      <div className="screen-head"><h1>Settings</h1></div>
      <h2>Look</h2>
      <div className="tabs">
        {THEMES.map((t) => (
          <button
            key={t}
            className={t === theme ? 'tab active' : 'tab'}
            aria-pressed={t === theme}
            onClick={() => {
              setChosen(t)
              void setTheme(t)
            }}
          >
            {NAMES[t]}
          </button>
        ))}
      </div>
    </div>
  )
}
