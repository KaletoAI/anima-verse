/** Game-Admin -> Setup in a real browser against a real server: what the smoke_*_admin_browser.mjs checks share.
 *
 *   PYTHON=/path/to/python       (default ./.venv/bin/python)
 *   PLAYWRIGHT=/path/to/playwright-core   (default: the newest one npx has cached)
 *   CHROME_BIN=/path/to/chrome   (default: the newest under ~/.cache/ms-playwright)
 *   BUNDLE=/path/to/folder       a Game-Admin built there (`vite build --outDir`) instead of the one in static/game_admin
 *
 * A temp world and instance on a free port (never 8000), without the lifespan: no agent loop, no queue, no LLM.
 */
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import { createServer } from 'node:net'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL, fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const newest = (dir, tail) => (existsSync(dir) ? readdirSync(dir) : []).sort().reverse().map(d => join(dir, d, tail)).find(existsSync)

/**
 * Runs `check(tools)` with a signed-in admin page and cleans up behind it.
 * `prepare`: Python for the fresh world, with the database open; what it assigns to `ready` comes back as `tools.ready`.
 * `shots`: folder of the screenshots, none without it.
 */
export async function withAdminBrowser({ name, shots, prepare = '' }, check) {
  const python = process.env.PYTHON ?? join(root, '.venv/bin/python')
  const driver = process.env.PLAYWRIGHT ?? newest(join(homedir(), '.npm/_npx'), 'node_modules/playwright-core')
  const chrome = process.env.CHROME_BIN ?? newest(join(homedir(), '.cache/ms-playwright'), 'chrome-headless-shell-linux64/chrome-headless-shell')
  assert.ok(driver && chrome, 'needs playwright-core (PLAYWRIGHT) and Chromium (CHROME_BIN)')
  const { chromium } = await import(pathToFileURL(join(driver, 'index.mjs')).href)

  const tmp = mkdtempSync(join(tmpdir(), name + '-browser-'))
  const world = join(tmp, 'world'), instance = join(tmp, 'instance')
  for (const dir of [world, instance]) mkdirSync(dir)
  if (shots) mkdirSync(shots, { recursive: true })
  const env = { ...process.env, PYTHONPATH: root, STORAGE_DIR: world, INSTANCE_DIR: instance, ANIMATION_CLIPS_DIR: join(tmp, 'clips') }
  mkdirSync(env.ANIMATION_CLIPS_DIR)
  let server, browser
  // Stopped from outside (a time limit, Ctrl+C) `finally` does not run, and the server would stay behind.
  for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.once(signal, () => { server?.kill('SIGKILL'); rmSync(tmp, { recursive: true, force: true }); process.exit(1) })

  try {
    const prep = spawnSync(python, ['-c', `
import json
from app.core import paths
paths.init(); paths.init_instance()
from app.core import config, db
config.load(paths.get_config_path()); db.init_schema()
from app.core import users
users.ensure_default_admin()
ready = None
${prepare}
print("READY " + json.dumps(ready))
`], { cwd: root, env, encoding: 'utf8' })
    assert.equal(prep.status, 0, prep.stderr)
    const ready = JSON.parse(prep.stdout.split('\n').find(line => line.startsWith('READY ')).slice(6))
    const password = /BOOTSTRAP ADMIN CREATED.*password='([^']+)'/.exec(prep.stdout + prep.stderr)?.[1]
    assert.ok(password, 'no bootstrap admin in the log')

    const port = await new Promise(done => { const s = createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => done(p)) }) })
    assert.notEqual(port, 8000)
    const base = `http://127.0.0.1:${port}`
    let output = ''
    server = spawn(python, ['-m', 'uvicorn', 'app.server:app', '--host', '127.0.0.1', '--port', String(port), '--lifespan', 'off'], { cwd: root, env })
    for (const stream of [server.stdout, server.stderr]) stream.on('data', chunk => { output += chunk })
    for (let i = 0; ; i++) {
      if (await fetch(base + '/health').then(r => r.ok, () => false)) break
      assert.ok(i < 240 && server.exitCode === null, 'server did not start: ' + output.slice(-2000))
      await new Promise(done => setTimeout(done, 250))
    }

    browser = await chromium.launch({ executablePath: chrome })
    const page = await (await browser.newContext({ viewport: { width: 1500, height: 950 }, locale: 'en-US' })).newPage()
    if (process.env.BUNDLE) {
      // On the context: a check may take back all routes of its page.
      const built = path => ({ path: join(process.env.BUNDLE, path) })
      await page.context().route(url => url.pathname === '/game-admin', route => route.fulfill(built('index.html')))
      await page.context().route(url => url.pathname.startsWith('/static/game_admin/'), route => route.fulfill(built(new URL(route.request().url()).pathname.slice('/static/game_admin/'.length))))
    }
    const errors = [], expected = []
    page.on('pageerror', e => errors.push(String(e)))
    // "No model yet" and "no furnishing job" are answered 404.
    const none = m => /status of 404/.test(m.text()) && /\/(meta|furnish)(\?|$)/.test(m.location().url)
    page.on('console', m => { if (m.type() === 'error' && !none(m) && !/status of (400|409|422)/.test(m.text())) errors.push(m.text() + ' ' + m.location().url) })
    const login = await page.request.post(base + '/auth/login', { data: { username: 'admin', password } })
    assert.equal(login.status(), 200, await login.text())

    const get = async () => (await page.request.get(base + '/admin/world-settings')).json()
    await check({
      page, base, ready, get,
      /** Saves the stored values with a change, past the page. */
      put: async (change, resets = []) => {
        const now = await get()
        change(now.values)
        return page.request.put(base + '/admin/world-settings', { data: { values: now.values, resets, base_revision: now.revision } })
      },
      /** config.json of the world as it stands on disk. */
      file: () => readFileSync(join(world, 'config.json'), 'utf8'),
      /** Opens Game-Admin -> Setup with these entries in localStorage. */
      openSetup: async (remembered = {}) => {
        await page.goto(base + '/game-admin')
        await page.evaluate(entries => { for (const [key, value] of Object.entries(entries)) localStorage.setItem(key, value) }, remembered)
        await page.reload()
        await page.getByRole('button', { name: 'Setup', exact: true }).or(page.getByRole('tab', { name: 'Setup', exact: true })).first().click()
      },
      /** Presses Save and gives the status of the answer. */
      save: async () => {
        const answer = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith('/admin/world-settings'))
        await page.getByRole('button', { name: 'Save', exact: true }).first().click()
        const status = (await answer).status()
        await page.waitForFunction(() => !document.querySelector('fieldset.ga-setup-content')?.disabled)
        return status
      },
      /** The sub-tabs of the open page, by place: the labels are translated. */
      tab: i => page.locator('.ga-setup-content > .ga-subtabs button').nth(i),
      unsaved: () => page.getByText('Unsaved changes').count(),
      shot: async file => { if (shots) await page.screenshot({ path: join(shots, file + '.png') }) },
      /** A case that breaks something on purpose names the console errors it causes. */
      expectErrors: re => { expected.push(re) },
      step: text => console.log('  ok  ', text),
    })
    assert.deepEqual(errors.filter(text => !expected.some(re => re.test(text))), [])
  } finally {
    await browser?.close()
    server?.kill()
    rmSync(tmp, { recursive: true, force: true })
  }
}
