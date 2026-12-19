import { beforeEach, describe, expect, it } from 'vitest'
import { useNova } from '../src/renderer/src/lib/store'

const ev = (type: string, data: Record<string, unknown>) => ({ type, at: '', data })

describe('event store', () => {
  beforeEach(() => useNova.setState({ task: null, approvals: [], controlling: null }))

  it('builds a live task from backend events', () => {
    const s = useNova.getState()
    s.startTask('t1', 'open notepad')
    s.apply(ev('task.status', { task_id: 't1', status: 'planning' }))
    s.apply(ev('task.plan', { task_id: 't1', goal: 'g', steps: ['Open Notepad'], clarification: '' }))
    s.apply(ev('step.started', { task_id: 't1', step_id: 1, index: 1, tool: 'launch_app', args: {}, description: 'Open Notepad', status: 'running' }))
    s.apply(ev('agent.control', { active: true, description: 'Open Notepad' }))
    expect(useNova.getState().controlling).toBe('Open Notepad')
    s.apply(ev('step.finished', { task_id: 't1', step_id: 1, index: 1, tool: 'launch_app', args: {}, description: 'Open Notepad', status: 'done', result: 'ok' }))
    s.apply(ev('task.finished', { task_id: 't1', status: 'completed', summary: 'Done!' }))
    const t = useNova.getState().task!
    expect(t.status).toBe('completed')
    expect(t.plan!.steps).toEqual(['Open Notepad'])
    expect(t.steps).toHaveLength(1)
    expect(t.steps[0].status).toBe('done')
    expect(useNova.getState().controlling).toBeNull()
  })

  it('ignores events for other tasks and tracks approvals', () => {
    const s = useNova.getState()
    s.startTask('t1', 'x')
    s.apply(ev('task.status', { task_id: 'other', status: 'failed' }))
    expect(useNova.getState().task!.status).toBe('queued')
    s.apply(ev('approval.requested', { id: 'a1', task_id: 't1', tool: 'click_at', args: {}, description: 'Click' }))
    expect(useNova.getState().approvals).toHaveLength(1)
    s.apply(ev('approval.closed', { id: 'a1', task_id: 't1' }))
    expect(useNova.getState().approvals).toHaveLength(0)
  })
})
