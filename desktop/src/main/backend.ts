// Starts, watches and stops the Python backend process.
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { EventEmitter } from 'node:events'

export type BackendState =
  | { status: 'starting' }
  | { status: 'ready'; url: string }
  | { status: 'crashed'; message: string }
  | { status: 'stopped' }

export interface BackendCommand {
  command: string
  args: string[]
  cwd?: string
}

/** Decide how to start the backend.
 *  1. NOVA_BACKEND_CMD (JSON array) for custom setups and tests.
 *  2. Packaged app: resources/backend/nova-backend(.exe), built with PyInstaller in Phase 5.
 *  3. Development: the backend's virtual environment, via `uv run`. */
export function resolveBackendCommand(opts: {
  isPackaged: boolean
  resourcesPath: string
  appPath: string
  env?: NodeJS.ProcessEnv
  platform?: NodeJS.Platform
}): BackendCommand {
  const env = opts.env ?? process.env
  const platform = opts.platform ?? process.platform
  if (env.NOVA_BACKEND_CMD) {
    const parts = JSON.parse(env.NOVA_BACKEND_CMD) as string[]
    if (!Array.isArray(parts) || parts.length === 0) throw new Error('NOVA_BACKEND_CMD must be a JSON array')
    return { command: parts[0], args: parts.slice(1) }
  }
  if (opts.isPackaged) {
    const exe = join(opts.resourcesPath, 'backend', platform === 'win32' ? 'nova-backend.exe' : 'nova-backend')
    return { command: exe, args: [] }
  }
  const backendDir = resolve(opts.appPath, '..', 'backend')
  return { command: 'uv', args: ['run', '--project', backendDir, 'nova-backend'], cwd: backendDir }
}

/** Parse the backend's readiness line: "NOVA_READY port=12345". */
export function parseReadyLine(line: string): number | null {
  const m = /^NOVA_READY port=(\d{2,5})\s*$/.exec(line.trim())
  return m ? Number(m[1]) : null
}

export class BackendManager extends EventEmitter {
  readonly token = randomBytes(32).toString('base64url')
  private child: ChildProcess | null = null
  private restarts = 0
  private stopping = false
  state: BackendState = { status: 'stopped' }

  constructor(
    private readonly cmd: BackendCommand,
    private readonly extraArgs: string[] = [],
    private readonly startTimeoutMs = 60_000
  ) {
    super()
  }

  get url(): string | null {
    return this.state.status === 'ready' ? this.state.url : null
  }

  private setState(s: BackendState): void {
    this.state = s
    this.emit('state', s)
  }

  start(): Promise<string> {
    this.stopping = false
    this.setState({ status: 'starting' })
    return new Promise((resolvePromise, reject) => {
      const child = spawn(this.cmd.command, [...this.cmd.args, '--port', '0', ...this.extraArgs], {
        cwd: this.cmd.cwd,
        // Token goes through the environment, not the command line, so other
        // processes cannot read it from the process list.
        env: { ...process.env, NOVA_TOKEN: this.token, PYTHONUNBUFFERED: '1' },
        windowsHide: true,
        // On macOS/Linux, give the backend its own process group so the whole
        // tree (uv -> python) can be stopped together.
        detached: process.platform !== 'win32',
        stdio: ['ignore', 'pipe', 'pipe']
      })
      this.child = child
      let settled = false
      let stderrTail = ''
      const timer = setTimeout(() => {
        if (!settled) {
          settled = true
          reject(new Error('The NOVA engine did not start in time.'))
          this.kill()
        }
      }, this.startTimeoutMs)

      let buf = ''
      child.stdout?.on('data', (d: Buffer) => {
        buf += d.toString()
        let idx: number
        while ((idx = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, idx)
          buf = buf.slice(idx + 1)
          const port = parseReadyLine(line)
          if (port && !settled) {
            settled = true
            clearTimeout(timer)
            const url = `http://127.0.0.1:${port}`
            this.setState({ status: 'ready', url })
            resolvePromise(url)
          }
        }
      })
      child.stderr?.on('data', (d: Buffer) => {
        stderrTail = (stderrTail + d.toString()).slice(-4000)
      })
      child.on('error', (err) => {
        if (!settled) {
          settled = true
          clearTimeout(timer)
          reject(err)
        }
      })
      child.on('exit', (code) => {
        this.child = null
        if (this.stopping) {
          this.setState({ status: 'stopped' })
          return
        }
        const message = `The NOVA engine stopped unexpectedly (code ${code}). ${stderrTail.slice(-500)}`
        if (!settled) {
          settled = true
          clearTimeout(timer)
          reject(new Error(message))
          return
        }
        this.setState({ status: 'crashed', message })
        // Recover from a crash once automatically; after that the user decides.
        if (this.restarts < 1) {
          this.restarts += 1
          this.start().catch(() => undefined)
        }
      })
    })
  }

  async request(path: string, init: RequestInit = {}): Promise<Response> {
    if (!this.url) throw new Error('Backend is not ready')
    return fetch(this.url + path, {
      ...init,
      headers: { 'X-Nova-Token': this.token, 'Content-Type': 'application/json', ...(init.headers ?? {}) }
    })
  }

  private kill(): void {
    const child = this.child
    if (!child || child.pid === undefined) return
    if (process.platform === 'win32') {
      // Kill the whole tree (uv -> python, or PyInstaller bootloader -> child).
      spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true })
    } else {
      const group = -child.pid
      try { process.kill(group, 'SIGTERM') } catch { child.kill('SIGTERM') }
      setTimeout(() => {
        if (child.exitCode === null) {
          try { process.kill(group, 'SIGKILL') } catch { child.kill('SIGKILL') }
        }
      }, 3000).unref()
    }
  }

  async stop(): Promise<void> {
    this.stopping = true
    if (!this.child) {
      this.setState({ status: 'stopped' })
      return
    }
    const child = this.child
    const exited = new Promise<boolean>((r) => {
      if (child.exitCode !== null) r(true)
      else child.once('exit', () => r(true))
    })
    const wait = (ms: number) => Promise.race([exited, new Promise<boolean>((r) => setTimeout(() => r(false), ms))])
    try {
      // Clean exit first: stops any task, closes the database and unloads nothing abruptly.
      await this.request('/api/shutdown', { method: 'POST' })
      if (await wait(6000)) return
    } catch {
      // backend may already be gone, or not answering
    }
    this.kill()
    await wait(5000)
  }
}

export function backendExists(cmd: BackendCommand): boolean {
  return cmd.command === 'uv' || existsSync(cmd.command)
}
