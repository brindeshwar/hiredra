// The main process: one window, the sidecar, and the only bridge between the two.

import { app, BrowserWindow, ipcMain, nativeTheme, session, shell, type IpcMainInvokeEvent } from 'electron'
import { join, resolve } from 'node:path'
import { Sidecar } from './sidecar'
import {
  CONTENT_SECURITY_POLICY,
  DEV_CONTENT_SECURITY_POLICY,
  exportFilePath,
  isAllowedCall,
  isAllowedPermission,
  isSafeExternal,
  isTheme,
  packetFilePath,
  windowOptions
} from './security'

// The app lives in <repo>/app; the pipeline and its data are one level up.
const repoRoot = resolve(app.getAppPath(), '..')
const packetsRoot = join(repoRoot, 'data', 'packets')
const exportsRoot = join(repoRoot, 'data', 'exports')
let win: BrowserWindow | null = null

const sidecar = new Sidecar(repoRoot, (s) => win?.webContents.send('hiredra:sidecar', s))

/** Only the app's own page may use the bridge. */
function fromApp(event: IpcMainInvokeEvent): boolean {
  const url = event.senderFrame?.url ?? ''
  const dev = process.env.ELECTRON_RENDERER_URL
  return (dev !== undefined && url.startsWith(dev)) || url.startsWith('file://')
}

function createWindow(): void {
  win = new BrowserWindow(windowOptions(join(__dirname, '../preload/index.cjs'), join(app.getAppPath(), 'brand', 'hydra.ico')))
  win.once('ready-to-show', () => win?.show())
  // Never navigate away from the app, never open a second window: links go to the system browser, checked.
  win.webContents.on('will-navigate', (e) => e.preventDefault())
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isSafeExternal(url)) void shell.openExternal(url)
    return { action: 'deny' }
  })
  if (process.env.ELECTRON_RENDERER_URL) void win.loadURL(process.env.ELECTRON_RENDERER_URL)
  else void win.loadFile(join(__dirname, '../renderer/index.html'))
}

// Windows shows our icon in the taskbar, not Electron's, only for an app that names itself.
app.setAppUserModelId('hiredra')

app.whenReady().then(() => {
  // Deny every permission except writing to the clipboard (the Copy buttons on the Apply screen).
  session.defaultSession.setPermissionRequestHandler((_wc, permission, done) => done(isAllowedPermission(permission)))
  session.defaultSession.setPermissionCheckHandler((_wc, permission) => isAllowedPermission(permission))
  // The built app's page carries the strict policy in its own HTML (added at build time); a page served by the dev
  // server gets the development policy here, because React's live reload needs one inline script.
  const policy = process.env.ELECTRON_RENDERER_URL ? DEV_CONTENT_SECURITY_POLICY : CONTENT_SECURITY_POLICY
  session.defaultSession.webRequest.onHeadersReceived((details, done) => {
    done({ responseHeaders: { ...details.responseHeaders, 'Content-Security-Policy': [policy] } })
  })

  ipcMain.handle('hiredra:call', async (event, method: string, path: string, body?: unknown) => {
    if (!fromApp(event)) throw new Error('refused: not the app')
    if (!isAllowedCall(method, path)) throw new Error(`refused: ${method} ${path}`)
    return sidecar.call(method, path, body)
  })
  ipcMain.handle('hiredra:sidecar-status', (event) => {
    if (!fromApp(event)) throw new Error('refused: not the app')
    return sidecar.status
  })
  ipcMain.handle('hiredra:open-packet-file', async (event, jobKey: string, name: string) => {
    if (!fromApp(event)) throw new Error('refused: not the app')
    const file = packetFilePath(packetsRoot, jobKey, name)
    if (!file) throw new Error('refused: not a packet file')
    const error = await shell.openPath(file)
    if (error) throw new Error(error)
  })
  ipcMain.handle('hiredra:open-export', async (event, name: string) => {
    if (!fromApp(event)) throw new Error('refused: not the app')
    const file = exportFilePath(exportsRoot, name)
    if (!file) throw new Error('refused: not an exported file')
    const error = await shell.openPath(file)
    if (error) throw new Error(error)
  })
  ipcMain.handle('hiredra:open-external', async (event, url: string) => {
    if (!fromApp(event)) throw new Error('refused: not the app')
    if (!isSafeExternal(url)) throw new Error('refused: not an http(s) link')
    await shell.openExternal(url)
  })
  ipcMain.handle('hiredra:theme', (event, theme: unknown) => {
    if (!fromApp(event)) throw new Error('refused: not the app')
    if (!isTheme(theme)) throw new Error('refused: not a theme')
    nativeTheme.themeSource = theme
  })

  createWindow()
  sidecar.start().catch(() => {
    /* the window shows the failure from the status */
  })
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('web-contents-created', (_e, contents) => {
  contents.on('will-attach-webview', (e) => e.preventDefault())
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})

// The service is stopped before the app is gone; the quit goes on once it is.
let stopped = false
app.on('will-quit', (e) => {
  if (stopped) return
  e.preventDefault()
  void sidecar.stop().finally(() => {
    stopped = true
    app.quit()
  })
})
