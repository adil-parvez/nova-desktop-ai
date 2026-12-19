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
