import { create } from 'zustand'
import type { Approval, BackendState, LiveTask, ModelReadiness, NovaEvent, Step } from './types'
import { NovaApi } from './api'

export type Page = 'home' | 'history' | 'settings'

interface State {
  page: Page
  backend: BackendState
  api: NovaApi | null
  connected: boolean
  model: ModelReadiness | null
  task: LiveTask | null
  approvals: Approval[]
  controlling: string | null
  pull: { model: string; status: string; completed?: number; total?: number; error?: string } | null
  setPage: (p: Page) => void
  setBackend: (b: BackendState) => void
  setApi: (a: NovaApi | null) => void
  setConnected: (c: boolean) => void
  setModel: (m: ModelReadiness | null) => void
  startTask: (id: string, instruction: string) => void
  apply: (e: NovaEvent) => void
}

function upsertStep(steps: Step[], s: Step): Step[] {
  const i = steps.findIndex((x) => x.step_id === s.step_id)
  if (i < 0) return [...steps, s]
  const copy = steps.slice()
  copy[i] = { ...copy[i], ...s }
  return copy
}

export const useNova = create<State>((set, get) => ({
  page: 'home',
  backend: { status: 'starting' },
  api: null,
  connected: false,
  model: null,
  task: null,
  approvals: [],
  controlling: null,
  pull: null,
  setPage: (page) => set({ page }),
  setBackend: (backend) => set({ backend }),
  setApi: (api) => set({ api }),
  setConnected: (connected) => set({ connected }),
  setModel: (model) => set({ model }),
  startTask: (id, instruction) => set({ task: { id, instruction, status: 'queued', steps: [] }, page: 'home' }),
  apply: (e) => {
    const d = e.data
    const task = get().task
    const mine = task && d.task_id === task.id
    switch (e.type) {
      case 'task.status':
        if (mine) set({ task: { ...task!, status: d.status } })
        break
      case 'task.plan':
        if (mine) set({ task: { ...task!, plan: { goal: d.goal, steps: d.steps, clarification: d.clarification } } })
        break
      case 'step.started':
      case 'step.finished':
        if (mine) set({ task: { ...task!, steps: upsertStep(task!.steps, d as Step) } })
        break
      case 'task.finished':
        if (mine) set({ task: { ...task!, status: d.status, summary: d.summary, error: d.error } })
        set({ controlling: null, approvals: get().approvals.filter((a) => a.task_id !== d.task_id) })
        break
      case 'approval.requested':
        set({ approvals: [...get().approvals.filter((a) => a.id !== d.id), d as Approval] })
        break
      case 'approval.closed':
        set({ approvals: get().approvals.filter((a) => a.id !== d.id) })
        break
      case 'agent.control':
        set({ controlling: d.active ? (d.description ?? 'Working') : null })
        break
      case 'model.pull':
        set({ pull: { model: d.model, status: d.status, completed: d.completed, total: d.total } })
        break
      case 'model.pull.done':
        set({ pull: d.ok ? null : { model: d.model, status: 'failed', error: d.error } })
        break
    }
  }
}))
