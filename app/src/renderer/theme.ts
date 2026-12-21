// Light, dark, or the same as the computer. The choice is kept on this computer. The main process sets it for the whole window
// (the title bar too), and the styles follow the system's own light/dark switch.

export const THEMES = ['system', 'light', 'dark'] as const
export type Theme = (typeof THEMES)[number]

const KEY = 'theme'

export function savedTheme(): Theme {
  const saved = localStorage.getItem(KEY)
  return THEMES.find((t) => t === saved) ?? 'system'
}

export function setTheme(theme: Theme): Promise<void> {
  localStorage.setItem(KEY, theme)
  return window.hiredra.setTheme(theme)
}
