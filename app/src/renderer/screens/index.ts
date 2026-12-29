// The screen registry: the menu and the router read only this list. Adding a feature is one new screen file and
// one line here.

import type { ComponentType } from 'react'
import type { Api } from '../api'
import { HomeScreen } from './Home'
import { RunScreen } from './RunPage'
import { ProfileScreen } from './Profile'
import { SettingsScreen } from './Settings'

export type ScreenProps = { api: Api; go: (id: string, arg?: string) => void; arg?: string }

export type Screen = { id: string; title: string; hint: string; component: ComponentType<ScreenProps> }

export const SCREENS: Screen[] = [
  { id: 'home', title: 'Home', hint: 'Your applications', component: HomeScreen },
  { id: 'run', title: 'Run', hint: 'The run, and the jobs it found', component: RunScreen },
  { id: 'profile', title: 'Profile', hint: 'What every résumé and score is built from', component: ProfileScreen },
  { id: 'settings', title: 'Settings', hint: 'The jobs you want, and how the app looks', component: SettingsScreen }
]
