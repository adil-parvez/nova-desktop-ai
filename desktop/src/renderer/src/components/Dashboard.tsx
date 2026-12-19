import { useEffect, useState } from 'react'
import { ArrowUp, Mic, Sparkles } from 'lucide-react'
import { useNova } from '@/lib/store'
import { TERMINAL, type TaskRow } from '@/lib/types'
import { TaskPanel } from './TaskPanel'
import { StatusBadge } from './StatusBadge'

const SUGGESTIONS = [
  'Open Notepad and type "Meeting notes for today"',
  'Open Calculator',
  'Open example.com and tell me what the page says',
  'Launch Chrome'
]

export function Dashboard() {
  const { api, task, model, startTask } = useNova()
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [recent, setRecent] = useState<TaskRow[]>([])
  const busy = !!task && !TERMINAL.includes(task.status)
  const ready = !!model?.provider_running && !!model?.model_installed

  useEffect(() => {
    if (!api) return
    api.get<{ tasks: TaskRow[] }>('/api/tasks?limit=5').then((r) => setRecent(r.tasks)).catch(() => undefined)
  }, [api, task?.status])

  async function submit(instruction: string) {
    const value = instruction.trim()
    if (!api || !value || busy) return
    setError(null)
    try {
      const { id } = await api.post<{ id: string }>('/api/tasks', { instruction: value })
      startTask(id, value)
      setText('')
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <div className="mx-auto flex h-full max-w-4xl flex-col gap-6 px-8 py-8">
      {!task && (
        <header className="pt-10 text-center">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-accent-600/15 text-accent-500">
            <Sparkles size={24} />
          </div>
          <h1 className="text-3xl font-semibold tracking-tight">What can I do for you?</h1>
          <p className="mt-2 text-zinc-500 dark:text-zinc-400">
            Tell NOVA what to do on your computer. Everything runs on this PC.
          </p>
        </header>
      )}

      {!ready && model && (
        <div role="alert" className="card border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          {model.message} <button className="ml-2 underline" onClick={() => useNova.getState().setPage('settings')}>Open AI settings</button>
        </div>
      )}

      <form
        className="card flex items-end gap-3 p-3"
        onSubmit={(e) => { e.preventDefault(); submit(text) }}
      >
        <textarea
          aria-label="Instruction"
          className="max-h-40 min-h-[44px] flex-1 resize-none bg-transparent px-2 py-2 text-base outline-none"
          placeholder={busy ? 'NOVA is working on a task...' : 'For example: open Notepad and write a shopping list'}
          value={text}
          disabled={busy}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(text) } }}
        />
        <button type="button" className="btn-ghost p-2" disabled title="Voice input is coming in a later version">
          <Mic size={18} />
        </button>
        <button type="submit" aria-label="Send" className="btn-primary p-2" disabled={busy || !text.trim() || !ready}>
          <ArrowUp size={18} />
        </button>
      </form>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}

      {task ? (
        <TaskPanel />
      ) : (
        <>
          <section>
            <p className="label mb-2">Try</p>
            <div className="grid grid-cols-2 gap-2">
              {SUGGESTIONS.map((s) => (
                <button key={s} className="card p-3 text-left text-sm hover:border-accent-400" onClick={() => setText(s)}>
                  {s}
                </button>
              ))}
            </div>
          </section>
          {recent.length > 0 && (
            <section>
              <p className="label mb-2">Recent tasks</p>
              <ul className="card divide-y divide-zinc-100 p-0 dark:divide-white/5">
                {recent.map((t) => (
                  <li key={t.id} className="flex items-center justify-between px-4 py-3 text-sm">
                    <span className="truncate pr-4">{t.instruction}</span>
                    <StatusBadge status={t.status} />
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  )
}
