import { useEffect } from 'react'
import { History as HistoryIcon, Home, Settings as SettingsIcon, Square } from 'lucide-react'
import { useNova, type Page } from '@/lib/store'
import { NovaApi } from '@/lib/api'
import type { BackendState, ModelReadiness } from '@/lib/types'
import { Dashboard } from './components/Dashboard'
import { History } from './components/History'
import { Settings } from './components/Settings'

const NAV: { page: Page; label: string; icon: typeof Home }[] = [
  { page: 'home', label: 'Home', icon: Home },
  { page: 'history', label: 'History', icon: HistoryIcon },
  { page: 'settings', label: 'Settings', icon: SettingsIcon }
]

export function useBackendConnection() {
  const { setBackend, setApi, setConnected, setModel, apply } = useNova()
  useEffect(() => {
    let closeEvents: (() => void) | null = null
    let poll: ReturnType<typeof setInterval> | null = null

    async function connect(state: BackendState) {
      setBackend(state)
      closeEvents?.()
      if (poll) clearInterval(poll)
      if (state.status !== 'ready') { setApi(null); return }
      const info = await window.nova.backend()
      const api = new NovaApi(info.url, info.token)
      setApi(api)
      closeEvents = api.events(apply, setConnected)
      const refresh = () => api.get<{ model: ModelReadiness }>('/api/status').then((s) => setModel(s.model)).catch(() => undefined)
      api.get<{ theme: 'system' | 'dark' | 'light' }>('/api/settings').then((st) => window.nova.setTheme(st.theme)).catch(() => undefined)
      refresh()
      poll = setInterval(refresh, 10_000)
    }

    window.nova.backend().then((b: any) => connect(b.state))
    const off = window.nova.onBackendState((s) => connect(s as BackendState))
    return () => { off(); closeEvents?.(); if (poll) clearInterval(poll) }
  }, [])
}

export function App() {
  useBackendConnection()
  const { page, setPage, backend, controlling, model } = useNova()

  useEffect(() => { window.nova.setControl(!!controlling, controlling ?? undefined) }, [controlling])

  return (
    <div className={`flex h-full ${controlling ? 'ring-4 ring-inset ring-red-500' : ''}`}>
      <nav className="flex w-56 flex-col gap-1 border-r border-zinc-200 p-3 dark:border-white/10" aria-label="Main">
        <div className="mb-4 px-3 pt-2 text-lg font-semibold tracking-tight">NOVA</div>
        {NAV.map(({ page: p, label, icon: Icon }) => (
          <button key={p} onClick={() => setPage(p)} aria-current={page === p ? 'page' : undefined}
            className={`btn justify-start ${page === p ? 'bg-zinc-200/70 dark:bg-white/10' : 'hover:bg-zinc-100 dark:hover:bg-white/5'}`}>
            <Icon size={16} />{label}
          </button>
        ))}
        <div className="mt-auto space-y-1 px-3 pb-2 text-xs text-zinc-500">
          <p className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${model?.model_installed && model.provider_running ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            {model ? `${model.model}${model.model_installed ? '' : ' (not installed)'}` : 'Checking AI model...'}
          </p>
          <p>Engine: {backend.status}</p>
        </div>
      </nav>
      <main className="relative flex-1 overflow-y-auto">
        {controlling && (
          <div role="status" className="sticky top-0 z-10 flex items-center justify-between bg-red-600 px-6 py-2 text-sm text-white">
            <span>NOVA is controlling your computer: {controlling}</span>
            <button className="flex items-center gap-1 font-medium underline" onClick={() => window.nova.stop()}>
              <Square size={12} fill="currentColor" />Stop (Ctrl+Alt+Esc)
            </button>
          </div>
        )}
        {backend.status === 'crashed' && (
          <div role="alert" className="m-6 card border-red-400 text-sm">
            The NOVA engine stopped. {backend.message}
            <button className="btn-primary mt-3" onClick={() => window.nova.restartBackend()}>Restart engine</button>
          </div>
        )}
        {backend.status === 'starting' && <p className="p-8 text-zinc-500">Starting NOVA...</p>}
        {backend.status === 'ready' && (page === 'home' ? <Dashboard /> : page === 'history' ? <History /> : <Settings />)}
      </main>
    </div>
  )
}
