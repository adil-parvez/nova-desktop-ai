export type TaskStatus =
  | 'queued' | 'planning' | 'running' | 'awaiting_approval'
  | 'completed' | 'failed' | 'needs_user' | 'cancelled' | 'timeout' | 'error' | 'interrupted'

export const TERMINAL: TaskStatus[] = ['completed', 'failed', 'needs_user', 'cancelled', 'timeout', 'error', 'interrupted']

export type StepStatus = 'running' | 'awaiting_approval' | 'done' | 'failed' | 'blocked' | 'denied'

export interface Step {
  step_id: number
  index: number
  tool: string
  args: Record<string, unknown>
  description: string
  thought?: string
  status: StepStatus
  result?: string
  verified?: boolean | null
  screenshot?: string | null
}

export interface Plan { goal: string; steps: string[]; clarification: string }

export interface LiveTask {
  id: string
  instruction: string
  status: TaskStatus
  plan?: Plan
  steps: Step[]
  summary?: string
  error?: string | null
}

export interface Approval {
  id: string
  task_id: string
  tool: string
  args: Record<string, unknown>
  description: string
  reason?: string | null
}

export interface TaskRow {
  id: string
  instruction: string
  status: TaskStatus
  summary: string | null
  error: string | null
  created_at: string | null
  finished_at: string | null
}

export interface ModelReadiness {
  provider_running: boolean
  provider_version?: string | null
  model: string
  model_installed: boolean
  loaded_models: string[]
  message: string
}

export interface NovaEvent { type: string; at: string; data: Record<string, any> }

export type BackendState =
  | { status: 'starting' } | { status: 'ready'; url: string }
  | { status: 'crashed'; message: string } | { status: 'stopped' }
