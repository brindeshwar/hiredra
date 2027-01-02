// The app's security rules, kept free of Electron imports so they can be tested on their own.
// Electron's own checklist, all on from day one: isolated, sandboxed renderers with no Node access, a strict
// content policy, no permissions, no navigation away from the app, links out only through a checked handler,
// files opened only from inside the packet and export folders, and requests to the sidecar only on a short list of routes.

import { resolve, sep } from 'node:path'

/** The options every app window is created with. A test reads these and checks each flag. */
export function windowOptions(preloadPath: string, iconPath: string) {
  return {
    width: 1360,
    height: 860,
    minWidth: 1000,
    minHeight: 640,
    show: false,
    title: 'Hiredra',
    icon: iconPath,
    autoHideMenuBar: true,
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      nodeIntegrationInWorker: false,
      nodeIntegrationInSubFrames: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      spellcheck: false
    }
  } as const
}

/** The content policy for the built app: its own scripts only; it never talks to the network directly. */
export const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'"
].join('; ')

/** The policy while developing (`npm run dev` only): React's live reload needs one inline script and a websocket to
 * the local dev server. The built app never uses this. */
export const DEV_CONTENT_SECURITY_POLICY = CONTENT_SECURITY_POLICY.replace(
  "script-src 'self'",
  "script-src 'self' 'unsafe-inline'"
).replace("connect-src 'self'", "connect-src 'self' ws://localhost:*")

/** The only permission a page may have: writing to the clipboard, for the Copy buttons. */
export function isAllowedPermission(permission: string): boolean {
  return permission === 'clipboard-sanitized-write'
}

/** A link the app may hand to the system browser: plain http(s) only. */
export function isSafeExternal(url: string): boolean {
  try {
    const u = new URL(url)
    return (u.protocol === 'https:' || u.protocol === 'http:') && u.username === '' && u.password === ''
  } catch {
    return false
  }
}

/** The looks the page may ask for; `system` follows the computer. */
export function isTheme(theme: unknown): theme is 'system' | 'light' | 'dark' {
  return theme === 'system' || theme === 'light' || theme === 'dark'
}

/** The files a packet may contain; nothing else is ever opened. */
export const PACKET_FILES = new Set([
  'cv.docx',
  'cv.pdf',
  'cover.docx',
  'cover.pdf',
  'payload.json',
  'claims.json',
  'form_scan.json',
  'answers.json'
])

/** The packet folder name for a job key: the same rule as hiredra/resume/packet.py's folder_name. */
export function packetFolder(jobKey: string): string {
  return jobKey.replace(/[^A-Za-z0-9._-]/g, '_').slice(0, 80)
}

/** The absolute path of a packet file, or null when the name or the result would leave the packets folder. */
export function packetFilePath(packetsRoot: string, jobKey: string, name: string): string | null {
  if (!PACKET_FILES.has(name)) return null
  const root = resolve(packetsRoot)
  const full = resolve(root, packetFolder(jobKey), name)
  return full.startsWith(root + sep) ? full : null
}

/** The résumé for no particular job (the Profile screen's Export). */
export const EXPORT_FILES = new Set(['resume.docx', 'resume.pdf'])

/** The absolute path of an exported file, or null when it is not one. */
export function exportFilePath(exportsRoot: string, name: string): string | null {
  return EXPORT_FILES.has(name) ? resolve(exportsRoot, name) : null
}

/** The sidecar routes the renderer may call, by method. Anything else is refused in the main process. */
const ROUTES: Record<string, RegExp[]> = {
  GET: [/^\/status$/, /^\/jobs(\?.*)?$/, /^\/jobs\/.+$/, /^\/run$/, /^\/run\/jobs(\?[a-z0-9=&]*)?$/, /^\/run\/check$/, /^\/runs(\/[a-f0-9]+)?$/, /^\/packets\/.+$/, /^\/apply\/.+$/, /^\/home$/, /^\/applications\/.+$/, /^\/settings\/(roles|experience|location|resume|score|file)$/, /^\/library\/(roles|wording)\?q=[^&#]*$/, /^\/library\/places\?q=[^&#]*(&countries_only=true)?$/, /^\/profile(\/history|\/rescore|\/prompt\/[a-z]+(\?name=[^&#]+)?)?$/],
  POST: [/^\/jobs\/.+\/(release|reject|open|decide|back|wrong-line)$/, /^\/run(\/stop|\/check)?$/, /^\/packets\/.+\/letter$/, /^\/runs\/[a-z]+$/, /^\/apply\/.+\/scan$/, /^\/applications\/.+\/(update|take-back|contacts)$/, /^\/settings\/(roles|experience)(\/reset)?$/, /^\/settings\/(location|resume|score|upload)$/, /^\/profile\/(check|save|restore|export|links)$/]
}

export function isAllowedCall(method: string, path: string): boolean {
  if (!path.startsWith('/') || path.includes('..') || path.includes('\\')) return false
  return (ROUTES[method] ?? []).some((re) => re.test(path))
}

/** The two files the Settings file page saves and loads (#94): what the Save dialog offers, by kind. */
export const FILE_KINDS = {
  settings: { route: '/settings/file', name: 'hiredra-settings.yml', filter: { name: 'Settings file', extensions: ['yml', 'yaml'] } },
  score: { route: '/settings/score-file', name: 'hiredra-score.json', filter: { name: 'Score file', extensions: ['json'] } }
} as const
export type FileKind = keyof typeof FILE_KINDS

export function isFileKind(kind: unknown): kind is FileKind {
  return kind === 'settings' || kind === 'score'
}

/** A file larger than this is not one of ours, and is not read. */
export const MAX_LOAD_BYTES = 20 * 1024 * 1024

/** The text a saved file holds: the settings file as it is, the score file as indented JSON. */
export function fileText(kind: FileKind, answer: unknown): string {
  if (kind === 'settings') return String((answer as { text?: unknown }).text ?? '')
  return JSON.stringify(answer, null, 2) + '\n'
}
