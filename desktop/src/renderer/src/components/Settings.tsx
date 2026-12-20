import { useEffect, useState } from 'react'
import { Download, FolderPlus, Trash2 } from 'lucide-react'
import { useNova } from '@/lib/store'

interface ModelsResp {
  installed: { name: string; size_bytes: number | null; parameter_size?: string; quantization?: string }[]
  selected: string
  recommended: { name: string; note: string }[]
  vision?: { model: string; enabled: boolean; installed: boolean; available: boolean; note: string; min_free_gb: number }
}

const gb = (b: number | null) => (b ? `${(b / 1e9).toFixed(1)} GB` : '')

const SEARCH_ENGINES = [
  { name: 'DuckDuckGo (no account, simple results)', url: 'https://html.duckduckgo.com/html/?q={query}' },
  { name: 'Bing', url: 'https://www.bing.com/search?q={query}' },
  { name: 'Brave Search', url: 'https://search.brave.com/search?q={query}' },
  { name: 'Google (may ask for a human check)', url: 'https://www.google.com/search?q={query}' }
]

export function Settings() {
  const { api, model, pull } = useNova()
  const [settings, setSettings] = useState<any>(null)
  const [folders, setFolders] = useState<string[]>([])
  const [models, setModels] = useState<ModelsResp | null>(null)
  const [modelsError, setModelsError] = useState<string | null>(null)
  const [hw, setHw] = useState<any>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function load() {
    if (!api) return
    setSettings(await api.get('/api/settings'))
    setFolders((await api.get<{ folders: string[] }>('/api/folders')).folders)
    setHw(await api.get('/api/hardware'))
    try { setModels(await api.get<ModelsResp>('/api/models')); setModelsError(null) } catch (e) { setModelsError((e as Error).message) }
  }
  useEffect(() => { load().catch((e) => setMsg(e.message)) }, [api, pull === null])

  async function save(next: any) {
    try {
      setSettings(await api!.put('/api/settings', next))
      if (next.theme !== settings.theme) window.nova.setTheme(next.theme)
      setMsg('Saved.')
    } catch (e) { setMsg((e as Error).message) }
  }
  async function addFolder() {
    const path = await window.nova.chooseFolder()
    if (!path) return
    try { setFolders((await api!.post<{ folders: string[] }>('/api/folders', { path })).folders) } catch (e) { setMsg((e as Error).message) }
  }
  async function removeFolder(path: string) {
    setFolders((await api!.del<{ folders: string[] }>(`/api/folders?path=${encodeURIComponent(path)}`)).folders)
  }
  async function pullModel(name: string) {
    try { await api!.post('/api/models/pull', { name }) } catch (e) { setMsg((e as Error).message) }
  }
  async function removeModel(name: string) {
    if (!confirm(`Remove ${name} from this PC? You can download it again later.`)) return
    try { await api!.del(`/api/models/${encodeURIComponent(name)}`); load() } catch (e) { setMsg((e as Error).message) }
  }
  async function selectModel(name: string) {
    await api!.post('/api/models/select', { name }); load()
  }
  async function clearHistory() {
    if (!confirm('Delete all task history and screenshots from this PC?')) return
    try { await api!.del('/api/tasks'); setMsg('History deleted.') } catch (e) { setMsg((e as Error).message) }
  }

  if (!settings) return <div className="p-8 text-zinc-500">Loading settings...</div>
  const installed = new Set(models?.installed.map((m) => m.name) ?? [])

  return (
    <div className="mx-auto max-w-4xl space-y-6 px-8 py-8">
      <h1 className="text-2xl font-semibold">Settings</h1>
      {msg && <p role="status" className="text-sm text-accent-500">{msg}</p>}

      <section className="card space-y-4">
        <h2 className="text-lg font-medium">AI model</h2>
        <p className="text-sm text-zinc-500">
          Engine: {model?.provider_running ? `Ollama ${model.provider_version ?? ''} is running` : 'Ollama is not running'} ·
          Selected: <strong>{models?.selected ?? settings.model.reasoning_model}</strong>
        </p>
        {modelsError && <p className="text-sm text-red-600">{modelsError} Install Ollama from ollama.com, then reopen NOVA.</p>}
        {pull && (
          <div className="text-sm">
            <p>Downloading {pull.model}: {pull.status} {pull.error ?? ''}</p>
            {pull.total ? <progress className="w-full" value={pull.completed ?? 0} max={pull.total} /> : null}
          </div>
        )}
        <ul className="divide-y divide-zinc-100 dark:divide-white/5">
          {(models?.recommended ?? []).map((r) => (
            <li key={r.name} className="flex items-center justify-between py-3">
              <div>
                <p className="font-medium">{r.name}</p>
                <p className="text-xs text-zinc-500">{r.note} {gb(models?.installed.find((m) => m.name === r.name)?.size_bytes ?? null)}</p>
              </div>
              <div className="flex gap-2">
                {installed.has(r.name) ? (
                  <>
                    {models?.selected !== r.name && <button className="btn-ghost" onClick={() => selectModel(r.name)}>Use</button>}
                    <button className="btn-ghost" aria-label={`Remove ${r.name}`} onClick={() => removeModel(r.name)}><Trash2 size={16} /></button>
                  </>
                ) : (
                  <button className="btn-primary" disabled={!!pull || !!modelsError} onClick={() => pullModel(r.name)}><Download size={16} />Download</button>
                )}
              </div>
            </li>
          ))}
        </ul>
        {models?.vision?.available && (
          <div className="space-y-2 rounded-lg border border-zinc-200 p-3 dark:border-white/10">
            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="font-medium">Vision model (optional): {models.vision.model}</p>
                <p className="text-xs text-zinc-500">{models.vision.note}</p>
              </div>
              {models.vision.installed ? (
                <button className="btn-ghost" aria-label={`Remove ${models.vision.model}`} onClick={() => removeModel(models.vision!.model)}><Trash2 size={16} /></button>
              ) : (
                <button className="btn-primary" disabled={!!pull || !!modelsError} onClick={() => pullModel(models.vision!.model)}><Download size={16} />Download</button>
              )}
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" aria-label="Use the vision model" checked={!!settings.model.vision_enabled}
                disabled={!models.vision.installed && !settings.model.vision_enabled}
                onChange={(e) => save({ ...settings, model: { ...settings.model, vision_enabled: e.target.checked } })} />
              Use it when NOVA cannot find a button by its name (off by default)
            </label>
            <p className="text-xs text-zinc-500">
              {models.vision.installed ? '' : 'Download it first. '}
              NOVA unloads the main model before each vision step and needs about {models.vision.min_free_gb} GB of free memory. Pictures of the screen stay on this PC.
            </p>
          </div>
        )}
        <div className="grid grid-cols-2 gap-4">
          <label className="text-sm">Context length (tokens)
            <select className="input mt-1" value={settings.model.num_ctx}
              onChange={(e) => save({ ...settings, model: { ...settings.model, num_ctx: Number(e.target.value) } })}>
              {[4096, 8192, 12288, 16384].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <label className="text-sm">Keep model in memory (minutes)
            <input type="number" min={0} max={120} className="input mt-1" value={settings.model.keep_alive_minutes}
              onChange={(e) => save({ ...settings, model: { ...settings.model, keep_alive_minutes: Number(e.target.value) } })} />
          </label>
        </div>
      </section>

      <section className="card space-y-3">
        <h2 className="text-lg font-medium">Approved folders</h2>
        <p className="text-sm text-zinc-500">NOVA can only save files inside these folders.</p>
        <ul className="space-y-1">
          {folders.map((f) => (
            <li key={f} className="flex items-center justify-between rounded-lg bg-zinc-100 px-3 py-2 text-sm dark:bg-white/5">
              <span className="truncate">{f}</span>
              <button className="btn-ghost p-1" aria-label={`Remove ${f}`} onClick={() => removeFolder(f)}><Trash2 size={14} /></button>
            </li>
          ))}
          {folders.length === 0 && <li className="text-sm text-zinc-500">No folders yet.</li>}
        </ul>
        <button className="btn-ghost -ml-2" onClick={addFolder}><FolderPlus size={16} />Add folder</button>
      </section>

      <section className="card space-y-3">
        <h2 className="text-lg font-medium">Safety limits</h2>
        <div className="grid grid-cols-2 gap-4">
          <label className="text-sm">Maximum actions per task
            <input type="number" min={1} max={200} className="input mt-1" value={settings.agent.max_actions}
              onChange={(e) => save({ ...settings, agent: { ...settings.agent, max_actions: Number(e.target.value) } })} />
          </label>
          <label className="text-sm">Task time limit (seconds)
            <input type="number" min={10} max={3600} className="input mt-1" value={settings.agent.task_timeout_s}
              onChange={(e) => save({ ...settings, agent: { ...settings.agent, task_timeout_s: Number(e.target.value) } })} />
          </label>
        </div>
        <p className="text-sm text-zinc-500">Apps NOVA may open: {settings.allowed_apps.join(', ')}</p>
        <p className="text-sm text-zinc-500">Emergency stop: <kbd className="rounded bg-zinc-200 px-1.5 dark:bg-white/10">Ctrl</kbd>+<kbd className="rounded bg-zinc-200 px-1.5 dark:bg-white/10">Alt</kbd>+<kbd className="rounded bg-zinc-200 px-1.5 dark:bg-white/10">Esc</kbd></p>
      </section>

      {settings.browser && (
        <section className="card space-y-3">
          <h2 className="text-lg font-medium">Web</h2>
          <label className="block text-sm">Search engine for web searches
            <select className="input mt-1" aria-label="Search engine" value={settings.browser.search_url}
              onChange={(e) => save({ ...settings, browser: { ...settings.browser, search_url: e.target.value } })}>
              {SEARCH_ENGINES.map((s) => <option key={s.url} value={s.url}>{s.name}</option>)}
              {!SEARCH_ENGINES.some((s) => s.url === settings.browser.search_url) &&
                <option value={settings.browser.search_url}>Custom</option>}
            </select>
          </label>
          <p className="text-sm text-zinc-500">NOVA uses its own browser window with a separate profile. If a site needs you to sign in, NOVA stops and asks you to sign in there yourself. It never types passwords, codes or card details.</p>
        </section>
      )}

      <section className="card space-y-3">
        <h2 className="text-lg font-medium">Appearance and startup</h2>
        <div className="grid grid-cols-2 gap-4">
          <label className="text-sm">Theme
            <select className="input mt-1" value={settings.theme} onChange={(e) => save({ ...settings, theme: e.target.value })}>
              <option value="system">Match Windows</option><option value="dark">Dark</option><option value="light">Light</option>
            </select>
          </label>
          <label className="flex items-center gap-2 pt-6 text-sm">
            <input type="checkbox" checked={settings.start_with_windows}
              onChange={async (e) => { const on = await window.nova.setStartup(e.target.checked); save({ ...settings, start_with_windows: on }) }} />
            Start NOVA when Windows starts
          </label>
        </div>
      </section>

      {hw && (
        <section className="card space-y-1 text-sm">
          <h2 className="mb-2 text-lg font-medium">This computer</h2>
          <p>{hw.cpu} · {hw.cpu_cores_physical} cores / {hw.cpu_cores_logical} threads</p>
          <p>RAM: {hw.ram_total_gb} GB total, {hw.ram_available_gb} GB free · Disk free: {hw.disk_free_gb} GB</p>
          {hw.notes.map((n: string) => <p key={n} className="text-amber-600">{n}</p>)}
        </section>
      )}

      <section className="card space-y-2">
        <h2 className="text-lg font-medium">Local data</h2>
        <p className="text-sm text-zinc-500">Your history stays on this PC and is never uploaded.</p>
        <button className="btn-ghost -ml-2 text-red-600" onClick={clearHistory}><Trash2 size={16} />Delete task history</button>
      </section>
    </div>
  )
}
