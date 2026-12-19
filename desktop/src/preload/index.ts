// The only bridge between the sandboxed UI and Electron. Keep it small.
import { contextBridge, ipcRenderer, type IpcRendererEvent } from 'electron'

type Listener<T> = (value: T) => void

function on<T>(channel: string, cb: Listener<T>): () => void {
  const handler = (_e: IpcRendererEvent, value: T) => cb(value)
  ipcRenderer.on(channel, handler)
  return () => ipcRenderer.removeListener(channel, handler)
}

const api = {
  backend: () => ipcRenderer.invoke('nova:backend'),
  stop: () => ipcRenderer.invoke('nova:stop'),
  restartBackend: () => ipcRenderer.invoke('nova:restart-backend'),
  chooseFolder: (): Promise<string | null> => ipcRenderer.invoke('nova:choose-folder'),
  setControl: (active: boolean, description?: string) => ipcRenderer.invoke('nova:control', active, description),
  setStartup: (enabled: boolean): Promise<boolean> => ipcRenderer.invoke('nova:set-startup', enabled),
  setTheme: (theme: 'system' | 'dark' | 'light') => ipcRenderer.invoke('nova:theme', theme),
  onBackendState: (cb: Listener<unknown>) => on('nova:backend-state', cb),
  onStopped: (cb: Listener<string>) => on('nova:stopped', cb),
  onOverlayText: (cb: Listener<string>) => on('nova:overlay-text', cb),
  overlayText: (): Promise<string> => ipcRenderer.invoke('nova:overlay-text-get')
}

contextBridge.exposeInMainWorld('nova', api)

export type NovaBridge = typeof api
