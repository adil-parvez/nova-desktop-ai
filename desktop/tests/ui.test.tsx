import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useNova } from '../src/renderer/src/lib/store'
import { NovaApi } from '../src/renderer/src/lib/api'
import { Dashboard } from '../src/renderer/src/components/Dashboard'
import { TaskPanel } from '../src/renderer/src/components/TaskPanel'

const stop = vi.fn()
;(window as any).nova = { stop, setControl: vi.fn(), chooseFolder: vi.fn() }

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  globalThis.fetch = vi.fn(async (url: any, init?: any) => new Response(JSON.stringify(handler(String(url), init)), { status: 200 })) as any
}

const ready = { provider_running: true, model: 'qwen3:4b', model_installed: true, loaded_models: [], message: 'Ready.' }

describe('Dashboard', () => {
  beforeEach(() => {
    useNova.setState({ api: new NovaApi('http://127.0.0.1:1', 'tok'), task: null, approvals: [], model: ready as any })
  })

  it('sends an instruction with the token and shows the task', async () => {
    const calls: [string, RequestInit | undefined][] = []
    mockFetch((url, init) => { calls.push([url, init]); return url.endsWith('/api/tasks') ? { id: 't9' } : { tasks: [] } })
    render(<Dashboard />)
    await userEvent.type(screen.getByLabelText('Instruction'), 'Open Notepad{enter}')
    await waitFor(() => expect(useNova.getState().task?.id).toBe('t9'))
    const post = calls.find(([u, i]) => u.endsWith('/api/tasks') && i?.method === 'POST')!
    expect((post[1]!.headers as any)['X-Nova-Token']).toBe('tok')
    expect(JSON.parse(post[1]!.body as string)).toEqual({ instruction: 'Open Notepad' })
  })

  it('blocks sending when the model is not installed', () => {
    mockFetch(() => ({ tasks: [] }))
    useNova.setState({ model: { ...ready, model_installed: false, message: "The model 'qwen3:4b' needs to be downloaded." } as any })
    render(<Dashboard />)
    expect(screen.getByRole('alert')).toHaveTextContent('needs to be downloaded')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })
})

describe('TaskPanel', () => {
  beforeEach(() => stop.mockClear())

  it('shows Stop while running and calls the stop bridge', async () => {
    useNova.setState({ task: { id: 't1', instruction: 'x', status: 'running', steps: [] }, approvals: [] })
    render(<TaskPanel />)
    await userEvent.click(screen.getByRole('button', { name: /stop/i }))
    expect(stop).toHaveBeenCalled()
  })

  it('approval card sends the decision', async () => {
    const calls: string[] = []
    mockFetch((url, init) => { calls.push(`${init?.method} ${url} ${init?.body}`); return { ok: true } })
    useNova.setState({
      api: new NovaApi('http://127.0.0.1:1', 'tok'),
      task: { id: 't1', instruction: 'x', status: 'awaiting_approval', steps: [] },
      approvals: [{ id: 'a1', task_id: 't1', tool: 'click_at', args: {}, description: 'Click at screen position (1, 2)' }]
    })
    render(<TaskPanel />)
    expect(screen.getByRole('dialog', { name: 'Approval needed' })).toHaveTextContent('Click at screen position (1, 2)')
    await userEvent.click(screen.getByRole('button', { name: "Don't allow" }))
    expect(calls[0]).toBe('POST http://127.0.0.1:1/api/approvals/a1 {"approved":false}')
  })

  it('shows the final report', () => {
    useNova.setState({ task: { id: 't1', instruction: 'x', status: 'completed', steps: [], summary: '2 + 3 = 5' }, approvals: [] })
    render(<TaskPanel />)
    expect(screen.getByText('2 + 3 = 5')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /stop/i })).toBeNull()
  })
})

describe('Settings', () => {
  it('changes the search engine and saves it', async () => {
    const { Settings } = await import('../src/renderer/src/components/Settings')
    const settings = {
      model: { reasoning_model: 'qwen3:4b', num_ctx: 8192 }, agent: { max_actions: 25, task_timeout_s: 600 },
      browser: { search_url: 'https://html.duckduckgo.com/html/?q={query}', snapshot_char_budget: 3000 },
      theme: 'system', start_with_windows: false, allowed_apps: ['notepad']
    }
    const puts: any[] = []
    mockFetch((url, init) => {
      if (url.endsWith('/api/settings') && init?.method === 'PUT') { const b = JSON.parse(init.body as string); puts.push(b); return b }
      if (url.endsWith('/api/settings')) return settings
      if (url.endsWith('/api/folders')) return { folders: [] }
      if (url.endsWith('/api/models')) return { installed: [], selected: 'qwen3:4b', recommended: [] }
      if (url.endsWith('/api/hardware')) return { cpu: 'Test CPU', notes: [] }
      return {}
    })
    useNova.setState({ api: new NovaApi('http://127.0.0.1:1', 'tok'), model: ready as any, pull: null } as any)
    render(<Settings />)
    const select = await screen.findByLabelText('Search engine')
    expect(select).toHaveValue('https://html.duckduckgo.com/html/?q={query}')
    await userEvent.selectOptions(select, 'Bing')
    await waitFor(() => expect(puts.at(-1)?.browser.search_url).toBe('https://www.bing.com/search?q={query}'))
    expect(screen.getByText(/never types passwords/)).toBeInTheDocument()
  })

  it('turns the optional vision model on once it is downloaded', async () => {
    const { Settings } = await import('../src/renderer/src/components/Settings')
    const settings = {
      model: { reasoning_model: 'qwen3:4b', num_ctx: 8192, vision_enabled: false, vision_model: 'qwen3-vl:4b' },
      agent: { max_actions: 25, task_timeout_s: 600 }, theme: 'system', start_with_windows: false, allowed_apps: []
    }
    const vision = { model: 'qwen3-vl:4b', enabled: false, installed: false, available: true, note: 'Optional.', min_free_gb: 4 }
    const puts: any[] = []
    mockFetch((url, init) => {
      if (url.endsWith('/api/settings') && init?.method === 'PUT') { const b = JSON.parse(init.body as string); puts.push(b); return b }
      if (url.endsWith('/api/settings')) return settings
      if (url.endsWith('/api/folders')) return { folders: [] }
      if (url.endsWith('/api/models')) return { installed: [], selected: 'qwen3:4b', recommended: [], vision }
      if (url.endsWith('/api/hardware')) return { cpu: 'Test CPU', notes: [] }
      return {}
    })
    useNova.setState({ api: new NovaApi('http://127.0.0.1:1', 'tok'), model: ready as any, pull: null } as any)
    const { unmount } = render(<Settings />)
    const box = await screen.findByLabelText('Use the vision model')
    expect(box).toBeDisabled()  // not downloaded yet
    expect(screen.getByText(/Download it first/)).toBeInTheDocument()
    unmount()
    vision.installed = true
    render(<Settings />)
    const on = await screen.findByLabelText('Use the vision model')
    expect(on).not.toBeChecked()
    await userEvent.click(on)
    await waitFor(() => expect(puts.at(-1)?.model.vision_enabled).toBe(true))
  })
})
