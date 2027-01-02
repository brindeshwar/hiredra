// Settings (#86): a menu of pages on the left. Each page is added here as it is built.

import { useState } from 'react'
import type { ScreenProps } from '.'
import { savedTheme, setTheme, THEMES, type Theme } from '../theme'
import { Experience } from './Experience'
import { Location } from './Location'
import { Resume } from './Resume'
import { Roles } from './Roles'
import { ScoreNumbers } from './ScoreNumbers'
import { SettingsFile } from './SettingsFile'

const PAGES = [
  { id: 'roles', title: 'Roles' },
  { id: 'experience', title: 'Experience' },
  { id: 'location', title: 'Location' },
  { id: 'resume', title: 'Résumé' },
  { id: 'file', title: 'Settings file' },
  { id: 'look', title: 'Look' },
  { id: 'score', title: 'Score numbers' }
] as const
type Page = (typeof PAGES)[number]['id']

export function SettingsScreen({ api }: ScreenProps) {
  const [page, setPage] = useState<Page>('roles')
  return (
    <div className="settings">
      <nav className="settings-menu" aria-label="Settings pages">
        {PAGES.map((p) => (
          <button key={p.id} aria-current={p.id === page ? 'page' : undefined} onClick={() => setPage(p.id)}>
            {p.title}
          </button>
        ))}
      </nav>
      {page === 'roles' ? (
        <Roles api={api} />
      ) : page === 'experience' ? (
        <Experience api={api} />
      ) : page === 'location' ? (
        <Location api={api} />
      ) : page === 'resume' ? (
        <Resume api={api} />
      ) : page === 'score' ? (
        <ScoreNumbers api={api} />
      ) : page === 'file' ? (
        <SettingsFile api={api} />
      ) : (
        <Look />
      )}
    </div>
  )
}

const NAMES: Record<Theme, string> = { system: 'Same as computer', light: 'Light', dark: 'Dark' }

function Look() {
  const [theme, setChosen] = useState(savedTheme)
  return (
    <div className="settings-page">
      <h1>Look</h1>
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
