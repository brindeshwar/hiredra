import { describe, expect, it } from 'vitest'
import { join, resolve } from 'node:path'
import {
  CONTENT_SECURITY_POLICY,
  DEV_CONTENT_SECURITY_POLICY,
  fileText,
  isAllowedCall,
  isFileKind,
  isAllowedPermission,
  isSafeExternal,
  isTheme,
  exportFilePath,
  packetFilePath,
  packetFolder,
  windowOptions
} from '../src/main/security'

describe('window options', () => {
  it('turns on every security flag', () => {
    const w = windowOptions('/x/preload.cjs', '/x/hydra.ico').webPreferences
    expect(w.contextIsolation).toBe(true)
    expect(w.sandbox).toBe(true)
    expect(w.nodeIntegration).toBe(false)
    expect(w.nodeIntegrationInWorker).toBe(false)
    expect(w.nodeIntegrationInSubFrames).toBe(false)
    expect(w.webSecurity).toBe(true)
    expect(w.allowRunningInsecureContent).toBe(false)
    expect(w.webviewTag).toBe(false)
    expect(w.preload).toBe('/x/preload.cjs')
  })

  it('has a strict content policy, loosened only for the dev server', () => {
    expect(CONTENT_SECURITY_POLICY).toContain("script-src 'self';")
    expect(CONTENT_SECURITY_POLICY).toContain("object-src 'none'")
    expect(CONTENT_SECURITY_POLICY).not.toContain('unsafe-eval')
    expect(CONTENT_SECURITY_POLICY).not.toContain("script-src 'self' 'unsafe-inline'")
    expect(CONTENT_SECURITY_POLICY).not.toContain('ws://')
    expect(DEV_CONTENT_SECURITY_POLICY).toContain("script-src 'self' 'unsafe-inline'")
    expect(DEV_CONTENT_SECURITY_POLICY).toContain('ws://localhost:*')
  })
})

describe('what the page may do', () => {
  it('only gets clipboard writing', () => {
    expect(isAllowedPermission('clipboard-sanitized-write')).toBe(true)
    for (const p of ['media', 'geolocation', 'notifications', 'clipboard-read', 'openExternal']) {
      expect(isAllowedPermission(p)).toBe(false)
    }
  })

  it('only opens plain http(s) links outside', () => {
    expect(isSafeExternal('https://boards.greenhouse.io/x/jobs/1')).toBe(true)
    expect(isSafeExternal('http://example.com')).toBe(true)
    for (const bad of ['file:///C:/x', 'javascript:alert(1)', 'mailto:a@b.c', 'https://u:p@x.com', 'not a url']) {
      expect(isSafeExternal(bad)).toBe(false)
    }
  })

  it('only asks for a look that exists', () => {
    expect(['system', 'light', 'dark'].every(isTheme)).toBe(true)
    expect([undefined, '', 'Dark', { theme: 'dark' }].some(isTheme)).toBe(false)
  })

  it('only calls the listed sidecar routes', () => {
    expect(isAllowedCall('GET', '/status')).toBe(true)
    expect(isAllowedCall('GET', '/jobs?view=ranked&limit=10&offset=0')).toBe(true)
    expect(isAllowedCall('GET', '/jobs/workday:acme:/job/x')).toBe(true)
    expect(isAllowedCall('POST', '/jobs/greenhouse:1/release')).toBe(true)
    expect(isAllowedCall('POST', '/runs/packets')).toBe(true)
    expect(['GET /run', 'POST /run', 'POST /run/stop'].every((r) => isAllowedCall(...(r.split(' ') as [string, string])))).toBe(true)
    expect(isAllowedCall('POST', '/run/other')).toBe(false)
    const page = ['GET /run/jobs?section=new&page=0&found=any', 'GET /run/check', 'POST /run/check', 'POST /jobs/greenhouse:1/open',
      'POST /jobs/greenhouse:1/decide', 'POST /jobs/greenhouse:1/back', 'POST /jobs/greenhouse:1/wrong-line',
      'GET /jobs/greenhouse:1/why', 'GET /packets/greenhouse:1/thumbnail', 'POST /packets/greenhouse:1/letter']
    expect(page.every((r) => isAllowedCall(...(r.split(' ') as [string, string])))).toBe(true)
    expect(isAllowedCall('GET', '/run/jobs?section=new;drop')).toBe(false)
    expect(isAllowedCall('POST', '/packets/greenhouse:1/cv.pdf')).toBe(false)
    expect(isAllowedCall('POST', '/apply/greenhouse:1/decision')).toBe(false) // batches left the app with #85
    expect(['GET /home', 'GET /applications/greenhouse:1', 'POST /applications/greenhouse:1/update',
      'POST /applications/workday:acme:/job/x/take-back', 'POST /applications/greenhouse:1/contacts']
      .every((r) => isAllowedCall(...(r.split(' ') as [string, string])))).toBe(true)
    expect(isAllowedCall('POST', '/applications/greenhouse:1/delete')).toBe(false)
    expect(['GET /settings/roles', 'GET /library/roles?q=ai%20eng', 'POST /settings/roles', 'POST /settings/roles/reset', 'GET /settings/experience', 'POST /settings/experience', 'POST /settings/experience/reset', 'GET /settings/location', 'POST /settings/location', 'GET /library/places?q=beng', 'GET /library/places?q=ger&countries_only=true', 'GET /settings/resume', 'POST /settings/resume', 'GET /library/wording?q=lev', 'GET /settings/score', 'POST /settings/score']
      .every((r) => isAllowedCall(...(r.split(' ') as [string, string])))).toBe(true)
    expect(isAllowedCall('GET', '/library/roles?q=a&limit=999')).toBe(false)
    expect(isAllowedCall('POST', '/settings/roles/delete')).toBe(false)
    expect(isAllowedCall('POST', '/settings/location/reset')).toBe(false)
    expect(isAllowedCall('POST', '/settings/resume/reset')).toBe(false)
    expect(isAllowedCall('POST', '/settings/score/reset')).toBe(false)
    expect(isAllowedCall('GET', '/library/places?q=x&limit=99')).toBe(false)
    for (const path of ['/profile', '/profile/history', '/profile/rescore', '/profile/prompt/job', '/profile/prompt/job?name=Example%20Labs']) expect(isAllowedCall('GET', path)).toBe(true)
    for (const path of ['check', 'save', 'restore', 'export', 'links']) expect(isAllowedCall('POST', `/profile/${path}`)).toBe(true)
    expect(isAllowedCall('POST', '/profile')).toBe(false)
    expect(isAllowedCall('GET', '/profile/prompt/../../status')).toBe(false)
    expect(isAllowedCall('GET', '/profile/prompt/job?other=1')).toBe(false)
    expect(isAllowedCall('POST', '/jobs/greenhouse:1')).toBe(false)
    expect(isAllowedCall('DELETE', '/runs/abc')).toBe(false)
    expect(isAllowedCall('GET', '/packets/../../.env')).toBe(false)
    expect(isAllowedCall('GET', 'status')).toBe(false)
    expect(isAllowedCall('GET', '/health')).toBe(false)
  })
})

describe('packet files', () => {
  const root = resolve('/tmp/packets')
  it('names folders like the Python side', () => {
    expect(packetFolder('workday:acme:/job/Pune/AI_R-1')).toBe('workday_acme__job_Pune_AI_R-1')
    expect(packetFolder('x'.repeat(100))).toHaveLength(80)
  })
  it('opens only known files inside the packet folder', () => {
    expect(packetFilePath(root, 'greenhouse:1', 'cv.pdf')).toBe(join(root, 'greenhouse_1', 'cv.pdf'))
    expect(packetFilePath(root, 'greenhouse:1', '../../.env')).toBeNull()
    expect(packetFilePath(root, 'greenhouse:1', 'notes.txt')).toBeNull()
    expect(exportFilePath(root, 'resume.pdf')).toBe(join(root, 'resume.pdf'))
    for (const name of ['../resume.pdf', 'resume.md', '']) expect(exportFilePath(root, name)).toBeNull()
    expect(packetFilePath(root, '../..', 'cv.pdf')).toBe(join(root, '.._..', 'cv.pdf'))
  })
})

describe('the settings and score files', () => {
  it('knows only its two kinds, and saves each as its own text', () => {
    expect(isFileKind('settings') && isFileKind('score')).toBe(true)
    expect(isFileKind('profile') || isFileKind(undefined)).toBe(false)
    expect(fileText('settings', { text: 'roles: {}\n' })).toBe('roles: {}\n')
    expect(JSON.parse(fileText('score', { kind: 'hiredra-score', version: 1 }))).toEqual({ kind: 'hiredra-score', version: 1 })
    expect(isAllowedCall('GET', '/settings/file') && isAllowedCall('POST', '/settings/upload')).toBe(true)
    expect(isAllowedCall('GET', '/settings/score-file')).toBe(false) // only the main process reads it, to save it
  })
})
