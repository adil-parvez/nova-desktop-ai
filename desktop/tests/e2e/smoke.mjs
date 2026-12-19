// Full-app smoke test: real Electron + real Python backend (scripted model, simulated
// computer) + real UI. Run: xvfb-run node tests/e2e/smoke.mjs  (after `npm run build`)
import { _electron as electron } from 'playwright-core'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { mkdirSync } from 'node:fs'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '../..')
const backendDir = resolve(root, '../backend')
const shots = resolve(root, 'test-results')
mkdirSync(shots, { recursive: true })
// Screenshots are evidence only; some headless CI displays cannot capture them.
const snap = async (w, name, opts = {}) => { try { await w.screenshot({ path: `${shots}/${name}`, ...opts }) } catch (e) { console.warn('screenshot skipped:', e.message) } }

const app = await electron.launch({
  args: [root, '--no-sandbox'],
  env: {
    ...process.env,
    NOVA_BACKEND_CMD: JSON.stringify(['uv', 'run', '--project', backendDir, 'python',
      resolve(backendDir, 'tests/e2e_support/scripted_backend.py')])
  }
})
const fail = async (msg) => { console.error('FAIL:', msg); try { const w = await app.firstWindow(); await w.screenshot({ path: `${shots}/fail.png` }); console.error((await w.locator('main').innerText()).slice(0, 1500)) } catch {} await app.close(); process.exit(1) }
try {
  const win = await app.firstWindow()
  await win.waitForSelector('text=What can I do for you?', { timeout: 60000 })
  await snap(win, '1-dashboard.png')
  await win.getByLabel('Instruction').fill('Open Notepad, type "Hello from NOVA." and save it')
  await win.getByRole('button', { name: 'Send' }).click()
  await win.waitForSelector('text=Current task', { timeout: 10000 })
  await win.getByRole('dialog', { name: 'Approval needed' }).waitFor({ timeout: 30000 })
  await snap(win, '2-approval.png')
  await win.getByRole('button', { name: 'Allow', exact: true }).click()
  await win.waitForSelector('text=saved it as hello.txt', { timeout: 30000 })
  await snap(win, '3-report.png')
  const steps = await win.getByLabel('Steps').locator('li').count()
  if (steps !== 4) await fail(`expected 4 steps, saw ${steps}`)
  await win.getByRole('button', { name: 'History' }).click()
  await win.waitForSelector('text=Activity history')
  await win.getByRole('button', { name: 'Settings' }).click()
  await win.waitForSelector('text=Approved folders')
  await snap(win, '4-settings.png', { fullPage: true })
  console.log('PASS: full app smoke test')
} catch (e) {
  await fail(e.message)
}
await app.close()
