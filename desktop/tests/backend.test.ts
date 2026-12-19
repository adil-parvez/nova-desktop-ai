// @vitest-environment node
import { resolve } from 'node:path'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { afterAll, describe, expect, it } from 'vitest'
import { BackendManager, parseReadyLine, resolveBackendCommand } from '../src/main/backend'

describe('resolveBackendCommand', () => {
  it('uses uv in development', () => {
    const c = resolveBackendCommand({ isPackaged: false, resourcesPath: '/r', appPath: '/repo/desktop', env: {} })
    expect(c.command).toBe('uv')
    expect(c.args).toEqual(['run', '--project', resolve('/repo/backend'), 'nova-backend'])
  })
  it('uses the bundled exe when packaged on Windows', () => {
    const c = resolveBackendCommand({ isPackaged: true, resourcesPath: 'C:/NOVA/resources', appPath: '', env: {}, platform: 'win32' })
    expect(c.command.replace(/\\/g, '/')).toBe('C:/NOVA/resources/backend/nova-backend.exe')
  })
  it('honours NOVA_BACKEND_CMD', () => {
    const c = resolveBackendCommand({ isPackaged: true, resourcesPath: '', appPath: '', env: { NOVA_BACKEND_CMD: '["py","-m","nova.main"]' } })
    expect(c).toEqual({ command: 'py', args: ['-m', 'nova.main'] })
  })
})

describe('parseReadyLine', () => {
  it('parses the ready line only', () => {
    expect(parseReadyLine('NOVA_READY port=51234\r')).toBe(51234)
    expect(parseReadyLine('INFO something else')).toBeNull()
    expect(parseReadyLine('NOVA_READY port=abc')).toBeNull()
  })
})

// Real Python backend process, started the same way Electron starts it in development.
describe('BackendManager with the real Python backend', () => {
  const dataDir = mkdtempSync(resolve(tmpdir(), 'nova-'))
  const mgr = new BackendManager(
    resolveBackendCommand({ isPackaged: false, resourcesPath: '', appPath: resolve(__dirname, '..'), env: {} }),
    ['--fake-computer', '--data-dir', dataDir]
  )
  afterAll(async () => { await mgr.stop() })

  it('starts, authenticates, and stops cleanly', async () => {
    const url = await mgr.start()
    expect(url).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/)
    const ok = await mgr.request('/api/health')
    expect((await ok.json()).computer).toBe('fake')
    const denied = await fetch(url + '/api/health')
    expect(denied.status).toBe(401)
    await mgr.stop()
    expect(mgr.state.status).toBe('stopped')
    await expect(fetch(url + '/api/health')).rejects.toThrow()
  }, 60_000)
})

describe('process cleanup', () => {
  it('leaves no backend process behind after stop', async () => {
    const dataDir = mkdtempSync(resolve(tmpdir(), 'nova-'))
    const mgr = new BackendManager(
      resolveBackendCommand({ isPackaged: false, resourcesPath: '', appPath: resolve(__dirname, '..'), env: {} }),
      ['--fake-computer', '--data-dir', dataDir]
    )
    await mgr.start()
    await mgr.stop()
    await new Promise((r) => setTimeout(r, 500))
    const { execFileSync } = await import('node:child_process')
    let left = ''
    if (process.platform === 'win32') {
      // List processes whose command line mentions this test's data folder.
      const script = `Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*nova-backend*' -and $_.CommandLine -like '*${dataDir.replace(/'/g, "''")}*' -and $_.Name -ne 'powershell.exe' } | ForEach-Object { $_.ProcessId }`
      left = execFileSync('powershell.exe', ['-NoProfile', '-Command', script]).toString().trim()
    } else {
      left = execFileSync('sh', ['-c', `pgrep -f "[n]ova-backend.*${dataDir}" || true`]).toString().trim()
    }
    expect(left).toBe('')
  }, 60_000)
})
