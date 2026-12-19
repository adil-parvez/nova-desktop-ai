import { useEffect, useState } from 'react'
import { useNova } from '@/lib/store'
import type { TaskRow } from '@/lib/types'
import { StatusBadge } from './StatusBadge'

interface Detail extends TaskRow { steps: { id: number; index: number; tool: string; status: string; result: string | null }[] }

export function History() {
  const api = useNova((s) => s.api)
  const [tasks, setTasks] = useState<TaskRow[]>([])
  const [open, setOpen] = useState<Detail | null>(null)

  useEffect(() => {
    api?.get<{ tasks: TaskRow[] }>('/api/tasks?limit=200').then((r) => setTasks(r.tasks)).catch(() => undefined)
  }, [api])

  async function show(id: string) {
    if (open?.id === id) return setOpen(null)
    setOpen(await api!.get<Detail>(`/api/tasks/${id}`))
  }

  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <h1 className="mb-6 text-2xl font-semibold">Activity history</h1>
      {tasks.length === 0 && <p className="text-zinc-500">No tasks yet.</p>}
      <ul className="space-y-2">
        {tasks.map((t) => (
          <li key={t.id} className="card p-0">
            <button className="flex w-full items-center justify-between gap-4 px-5 py-4 text-left" onClick={() => show(t.id)}>
              <div className="min-w-0">
                <p className="truncate font-medium">{t.instruction}</p>
                <p className="text-xs text-zinc-500">{t.created_at ? new Date(t.created_at).toLocaleString() : ''}</p>
              </div>
              <StatusBadge status={t.status} />
            </button>
            {open?.id === t.id && (
              <div className="border-t border-zinc-100 px-5 py-4 text-sm dark:border-white/5">
                <p className="whitespace-pre-wrap">{open.summary || open.error}</p>
                <ol className="mt-3 space-y-1 text-xs text-zinc-500">
                  {open.steps.map((s) => (
                    <li key={s.id}>#{s.index} {s.tool}: {s.status} {s.result ? `- ${s.result.slice(0, 160)}` : ''}</li>
                  ))}
                </ol>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
