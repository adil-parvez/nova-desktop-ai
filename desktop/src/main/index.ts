import { app, BrowserWindow, dialog, globalShortcut, ipcMain, Menu, nativeTheme, screen, shell, Tray } from 'electron'
import { join } from 'node:path'
import { BackendManager, resolveBackendCommand, type BackendState } from './backend'

export const STOP_HOTKEY = 'Control+Alt+Escape'

let mainWindow: BrowserWindow | null = null
let overlay: BrowserWindow | null = null
let overlayText = 'NOVA is working'
let tray: Tray | null = null
let quitting = false

const backend = new BackendManager(
  resolveBackendCommand({ isPackaged: app.isPackaged, resourcesPath: process.resourcesPath, appPath: app.getAppPath() }),
  process.env.NOVA_FAKE_COMPUTER === '1' ? ['--fake-computer'] : []
)

function rendererUrl(page: 'index' | 'overlay'): { url?: string; file?: string } {
  const dev = process.env.ELECTRON_RENDERER_URL
  if (!app.isPackaged && dev) return { url: `${dev}/${page}.html` }
  return { file: join(__dirname, `../renderer/${page}.html`) }
}

function secureWebPreferences(): Electron.WebPreferences {
  return {
    preload: join(__dirname, '../preload/index.js'),
    contextIsolation: true,
    nodeIntegration: false,
    sandbox: true,
    webSecurity: true
  }
}

function createMainWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    show: false,
    title: 'NOVA Desktop AI',
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#0b0d12' : '#f7f7fb',
    autoHideMenuBar: true,
    webPreferences: secureWebPreferences()
  })
  mainWindow.once('ready-to-show', () => mainWindow?.show())
  // Never open new windows inside the app; links go to the user's browser.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (e) => e.preventDefault())
  mainWindow.on('close', (e) => {
    if (!quitting && tray) {
      e.preventDefault()
      mainWindow?.hide()
    }
  })
  const target = rendererUrl('index')
  if (target.url) mainWindow.loadURL(target.url)
  else mainWindow.loadFile(target.file!)
}

/** Small always-on-top banner shown while NOVA controls the mouse and keyboard.
 *  It is not focusable, so it never steals input from the app being controlled. */
function showOverlay(description: string): void {
  if (!overlay) {
    const { width } = screen.getPrimaryDisplay().workAreaSize
    overlay = new BrowserWindow({
      width: 460,
      height: 56,
      x: Math.round(width / 2 - 230),
      y: 8,
      frame: false,
      transparent: true,
      resizable: false,
      movable: false,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      show: false,
      webPreferences: secureWebPreferences()
    })
    overlay.setAlwaysOnTop(true, 'screen-saver')
    overlay.setIgnoreMouseEvents(true)
    const target = rendererUrl('overlay')
    if (target.url) overlay.loadURL(target.url)
    else overlay.loadFile(target.file!)
    overlay.on('closed', () => (overlay = null))
    // The first text was sent before the page had loaded, so the first banner only
    // said "NOVA is working". Re-send the latest text once the page is ready.
    overlay.webContents.on('did-finish-load', () => overlay?.webContents.send('nova:overlay-text', overlayText))
  }
  overlayText = description
  overlay.webContents.send('nova:overlay-text', description)
  overlay.showInactive()
}

function hideOverlay(): void {
  overlay?.hide()
}

async function emergencyStop(source: string): Promise<void> {
  hideOverlay()
  try {
    await backend.request('/api/tasks/stop', { method: 'POST' })
  } catch {
    // If the backend is unreachable there is nothing running to stop.
  }
  mainWindow?.webContents.send('nova:stopped', source)
}

function createTray(): void {
  try {
    tray = new Tray(join(__dirname, '../../resources/tray.png'))
  } catch {
    tray = null
    return
  }
  tray.setToolTip('NOVA Desktop AI')
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: 'Open NOVA', click: () => mainWindow?.show() },
      { label: 'Stop current task', click: () => emergencyStop('tray') },
      { type: 'separator' },
      { label: 'Quit', click: () => { quitting = true; app.quit() } }
    ])
  )
  tray.on('click', () => mainWindow?.show())
}

function registerIpc(): void {
  ipcMain.handle('nova:backend', () => ({ url: backend.url, token: backend.token, state: backend.state }))
  ipcMain.handle('nova:stop', () => emergencyStop('button'))
  ipcMain.handle('nova:restart-backend', async () => {
    await backend.stop()
    return backend.start()
  })
  ipcMain.handle('nova:choose-folder', async () => {
    const res = await dialog.showOpenDialog(mainWindow!, {
      title: 'Choose a folder NOVA may use',
      properties: ['openDirectory', 'createDirectory']
    })
    return res.canceled ? null : res.filePaths[0]
  })
  ipcMain.handle('nova:control', (_e, active: boolean, description?: string) => {
    if (active) showOverlay(description ?? 'NOVA is working')
    else hideOverlay()
  })
  ipcMain.handle('nova:set-startup', (_e, enabled: boolean) => {
    app.setLoginItemSettings({ openAtLogin: Boolean(enabled) })
    return app.getLoginItemSettings().openAtLogin
  })
  ipcMain.handle('nova:theme', (_e, theme: 'system' | 'dark' | 'light') => {
    nativeTheme.themeSource = theme
  })
}

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    mainWindow?.show()
    mainWindow?.focus()
  })

  app.whenReady().then(async () => {
    registerIpc()
    backend.on('state', (s: BackendState) => {
      mainWindow?.webContents.send('nova:backend-state', s)
      if (s.status !== 'ready') hideOverlay()
    })
    createMainWindow()
    createTray()
    if (!globalShortcut.register(STOP_HOTKEY, () => emergencyStop('hotkey'))) {
      console.warn(`Could not register ${STOP_HOTKEY}; another app may be using it.`)
    }
    try {
      await backend.start()
    } catch (err) {
      mainWindow?.webContents.send('nova:backend-state', { status: 'crashed', message: String(err) })
    }
  })

  app.on('before-quit', async (e) => {
    if (backend.state.status === 'stopped') return
    e.preventDefault()
    quitting = true
    globalShortcut.unregisterAll()
    await backend.stop()
    app.exit(0)
  })

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin' && !tray) app.quit()
  })
}
