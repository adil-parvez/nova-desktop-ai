import { useEffect, useState } from 'react'
import { Check, CircleDashed, Loader2, OctagonX, ShieldAlert, Square, X } from 'lucide-react'
import { useNova } from '@/lib/store'
import { TERMINAL, type Approval, type Step } from '@/lib/types'
import { StatusBadge } from './StatusBadge'

function StepIcon({ s }: { s: Step }) {
  if (s.status === 'running') return <Loader2 size={16} className="animate-spin text-accent-500" />
  if (s.status === 'done') return <Check size={16} className="text-emerald-500" />
  if (s.status === 'awaiting_approval') return <ShieldAlert size={16} className="text-amber-500" />
  if (s.status === 'failed' || s.status === 'blocked') return <OctagonX size={16} className="text-red-500" />
  return <CircleDashed size={16} className="text-zinc-400" />
}

function Screenshot({ name }: { name: string }) {
  const api = useNova((s) => s.api)
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let url: string | null = null
    api?.screenshotUrl(name).then((u) => setSrc((url = u))).catch(() => undefined)
    return () => { if (url) URL.revokeObjectURL(url) }
  }, [api, name])
  return src ? <img src={src} alt="Screen after this step" className="mt-2 max-h-28 rounded-lg border border-zinc-200 dark:border-white/10" /> : null
}

export function ApprovalCard({ a }: { a: Approval }) {
  const api = useNova((s) => s.api)
  const [busy, setBusy] = useState(false)
  async function decide(approved: boolean) {
    setBusy(true)
    try { await api?.post(`/api/approvals/${a.id}`, { approved }) } finally { setBusy(false) }
  }
  return (
    <div role="dialog" aria-label="Approval needed" className="card border-amber-400 bg-amber-50 dark:border-amber-500/40 dark:bg-amber-500/10">
      <div className="flex items-start gap-3">
        <ShieldAlert className="mt-0.5 text-amber-500" size={20} />
        <div className="flex-1">
          <p className="font-medium">NOVA wants to: {a.description}</p>
          {a.reason && <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">Why: {a.reason}</p>}
          <div className="mt-3 flex gap-2">
            <button className="btn-primary" disabled={busy} onClick={() => decide(true)}><Check size={16} />Allow</button>
            <button className="btn-ghost" disabled={busy} onClick={() => decide(false)}><X size={16} />Don't allow</button>
          </div>
        </div>
      </div>
    </div>
  )
}

export function TaskPanel() {
  const { task, approvals } = useNova()
  if (!task) return null
  const running = !TERMINAL.includes(task.status)
  const mine = approvals.filter((a) => a.task_id === task.id)

  return (
    <section className="flex flex-col gap-4 pb-8" aria-label="Current task">
      <div className="card">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="label">Current task</p>
            <p className="mt-1 text-lg font-medium">{task.instruction}</p>
          </div>
          <div className="flex items-center gap-2">
            <StatusBadge status={task.status} />
            {running && (
              <button className="btn-danger" onClick={() => window.nova.stop()} title="Stop (Ctrl+Alt+Esc)">
                <Square size={14} fill="currentColor" /> Stop
              </button>
            )}
          </div>
        </div>
        {task.plan && task.plan.steps.length > 0 && (
          <ol className="mt-4 list-decimal space-y-1 pl-5 text-sm text-zinc-600 dark:text-zinc-400">
            {task.plan.steps.map((s, i) => <li key={i}>{s}</li>)}
          </ol>
        )}
        {task.status === 'planning' && <p className="mt-3 flex items-center gap-2 text-sm text-zinc-500"><Loader2 size={14} className="animate-spin" />Thinking about the steps... this can take a little while on CPU.</p>}
      </div>

      {!running && (
        <div className={`card ${task.status === 'completed' ? 'border-emerald-400/50' : 'border-red-400/40'}`}>
          <p className="label">Report</p>
          <p className="mt-1 whitespace-pre-wrap">{task.summary || task.error || 'Finished.'}</p>
          <button className="btn-ghost mt-3 -ml-2" onClick={() => useNova.setState({ task: null })}>New task</button>
        </div>
      )}

      {mine.map((a) => <ApprovalCard key={a.id} a={a} />)}

      {task.steps.length > 0 && (
        <ul className="card space-y-3" aria-label="Steps">
          {task.steps.map((s) => (
            <li key={s.step_id} className="flex gap-3">
              <div className="pt-0.5"><StepIcon s={s} /></div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-sm font-medium">{s.description}</p>
                  <StatusBadge status={s.status} />
                </div>
                {s.result && <p className="mt-1 whitespace-pre-wrap break-words text-xs text-zinc-500 dark:text-zinc-400">{s.result.slice(0, 600)}</p>}
                {s.verified === false && <p className="mt-1 text-xs text-amber-600">NOVA could not confirm this step worked.</p>}
                {s.screenshot && <Screenshot name={s.screenshot.split(/[\\/]/).pop()!} />}
              </div>
            </li>
          ))}
        </ul>
      )}

    </section>
  )
}
