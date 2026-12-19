import type { StepStatus, TaskStatus } from '@/lib/types'

const LABELS: Record<string, [string, string]> = {
  queued: ['Queued', 'bg-zinc-500/15 text-zinc-500'],
  planning: ['Planning', 'bg-accent-500/15 text-accent-500'],
  running: ['Running', 'bg-accent-500/15 text-accent-500'],
  awaiting_approval: ['Needs your OK', 'bg-amber-500/15 text-amber-600'],
  completed: ['Done', 'bg-emerald-500/15 text-emerald-600'],
  done: ['Done', 'bg-emerald-500/15 text-emerald-600'],
  failed: ['Failed', 'bg-red-500/15 text-red-600'],
  error: ['Error', 'bg-red-500/15 text-red-600'],
  timeout: ['Timed out', 'bg-red-500/15 text-red-600'],
  needs_user: ['Needs you', 'bg-amber-500/15 text-amber-600'],
  cancelled: ['Stopped', 'bg-zinc-500/15 text-zinc-500'],
  interrupted: ['Interrupted', 'bg-zinc-500/15 text-zinc-500'],
  blocked: ['Blocked', 'bg-red-500/15 text-red-600'],
  denied: ['Denied', 'bg-zinc-500/15 text-zinc-500']
}

export function StatusBadge({ status }: { status: TaskStatus | StepStatus }) {
  const [label, cls] = LABELS[status] ?? [status, 'bg-zinc-500/15 text-zinc-500']
  return <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-medium ${cls}`}>{label}</span>
}
