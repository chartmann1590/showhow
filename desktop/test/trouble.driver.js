'use strict'
// Breaks a real recording in every way we know of, against a pretend server. Start it with SHOWHOW_TEST=<folder>,
// SHOWHOW_TEST_DRIVER=../test/trouble.driver.js and SHOWHOW_PROFILE=<empty folder>, first with SCENE=break, then SCENE=after.
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')
const { app, shell, BrowserWindow } = require('electron')
const { bringInFront } = require('../src/windowrect')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const out = process.env.SHOWHOW_TEST
const log = (...a) => fs.appendFileSync(path.join(out, 'result.txt'), `${a.join(' ')}\n`)
const until = async (what, fn, ms = 25000) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(100)) { const v = await fn(); if (v) return v } throw new Error(`timed out: ${what}`) }
const must = (ok, what) => { log(ok ? 'ok  ' : 'FAIL', what); if (!ok) process.exitCode = 1 }

module.exports = async (t) => {
  shell.openExternal = async () => {}
  let offer = '9.0.0'
  const got = {}, finished = [], problems = []
  const server = http.createServer(async (q, r) => {
    const parts = []; for await (const p of q) parts.push(p)
    const body = Buffer.concat(parts), u = new URL(q.url, 'http://x'), say = (o) => { r.setHeader('Content-Type', 'application/json'); r.end(JSON.stringify(o)) }
    const id = u.pathname.split('/')[3]
    if (u.pathname === '/api/device/start') return say({ user_code: 'TEST', device_code: 'd', path: '/', expires_in: 60, interval: 0.2 })
    if (u.pathname === '/api/device/token') return say({ status: 'approved', token: 'test', user: { name: 'Test', email: 't@example.com' } })
    if (u.pathname === '/api/problems') { problems.push(JSON.parse(body)); return say({ ok: true }) }
    if (u.pathname === '/api/downloads') return say({ files: ['windows', 'mac'].map((system) => ({ system, arch: process.arch, version: offer })) })
    if (u.pathname === '/api/recordings' && q.method === 'POST') { const n = String(Object.keys(got).length + 1).padStart(16, '0'); got[n] = []; return say({ id: n }) }
    if (u.pathname === '/api/recordings') return say([])
    if (u.pathname.endsWith('/upload')) { if (q.method === 'PUT') got[id].push(body); return say({ offset: Buffer.concat(got[id]).length, status: 'uploading' }) }
    if (u.pathname.endsWith('/finish')) { finished.push({ size: Buffer.concat(got[id]).length, ...JSON.parse(body) }); return say({ ok: true }) }
    say({ ok: true })
  }).listen(0, '127.0.0.1')
  await new Promise((r) => server.once('listening', r))
  const home = () => t.windows().win
  const page = (code) => home().webContents.executeJavaScript(code)
  const shot = async (name) => { t.publish(); await sleep(500); fs.writeFileSync(path.join(out, `${name}.png`), (await home().webContents.capturePage()).toPNG()) }
  const begin = async (title) => { const s = (await t.sources()).find((x) => x.kind === 'screen'); await t.record({ sourceId: s.id, title, mic: false }); await until('recording', () => t.live()?.phase === 'live'); await until('video', () => t.live()?.bytes > 60000) }
  const sent = async (n, what) => { await until(what, () => finished.length === n); must(finished[n - 1].size > 50000 && finished[n - 1].duration > 0, `${what}: ${finished[n - 1].size >> 10} KB, ${finished[n - 1].duration.toFixed(1)} s`) }
  try {
    await sleep(1500)
    if (process.env.SCENE === 'after') {
      const j = t.view().jobs
      must(j.length === 1 && j[0].held && j[0].title === 'Killed', 'after a forced stop the recording is there and waits')
      await until('home', () => page("!document.getElementById('home').hidden")); await shot('after')
      await t.connect(`http://127.0.0.1:${server.address().port}`); await until('connected', () => t.view().connected)
      await sleep(1500); must(finished.length === 0, 'it is not sent without asking')
      await until('the button', () => page("(()=>{const b=[...document.querySelectorAll('.held .primary')][0]; b?.click(); return !!b})()"))
      await sent(1, 'sent after choosing Make the guide')
      await until('report', () => problems.some((p) => /closed during a recording/.test(p.message))); must(true, 'the server was told')
      log('DONE'); app.exit(process.exitCode || 0); return
    }
    await t.connect(`http://127.0.0.1:${server.address().port}`); await until('connected', () => t.view().connected)
    log('shortcut', t.view().shortcut)
    await until('update', () => t.view().update === '9.0.0'); must(true, 'a newer version is noticed')

    await page("document.getElementById('about-btn').click()"); await sleep(600)
    must(await page("document.getElementById('about').open && document.getElementById('about-version').textContent") === `Version ${app.getVersion()}`, 'About shows this version'); await shot('about')
    must(await page("document.getElementById('about-check').textContent") === 'Get version 9.0.0', 'About offers the update'); offer = app.getVersion()
    await page("app.checkUpdate()"); await sleep(300); await page('check()'); await sleep(500)
    must(await page("document.getElementById('about-state').textContent") === 'You have the latest version.', 'Check for updates says when it is current'); await page("document.getElementById('about').close()")

    await begin('Normal')
    const hud = t.windows().hud
    must(bringInFront(hud) === false, 'controls start in front')
    const big = new BrowserWindow({ width: 700, height: 500, show: true, title: 'Another app' }); big.maximize(); big.focus(); await sleep(500)
    const koffi = require('koffi'), num = (w) => Number(w.getNativeWindowHandle().readBigInt64LE())
    if (process.platform === 'win32') koffi.load('user32.dll').func('bool __stdcall SetWindowPos(intptr_t a, intptr_t b, int c, int d, int e, int f, uint32_t g)')(num(hud), num(big), 0, 0, 0, 0, 0x13)
    await sleep(2600); must(bringInFront(hud) === false, 'controls came back in front after slipping behind another app')
    hud.close(); await sleep(400); must(!hud.isDestroyed() && home().isVisible(), 'closing the controls opens the main window instead')
    let said = ''; await t.record({ sourceId: 'x' }).catch((e) => { said = e.message }); must(/already running/.test(said), 'starting twice is explained')
    must(await page("!document.getElementById('now').hidden && document.getElementById('setup').hidden"), 'the main window shows the running recording'); await shot('recording')
    await page("document.getElementById('now-pause').click()"); await until('paused', () => t.live().pausedAt); await page("document.getElementById('now-pause').click()"); await until('resumed', () => !t.live().pausedAt)
    await page("document.getElementById('now-finish').click()"); big.destroy(); await sent(1, 'finished from the main window')

    await begin('Controls crash'); t.windows().hud.webContents.forcefullyCrashRenderer()
    await until('new controls', () => { const h = t.windows().hud; return h && !h.isDestroyed() && !h.webContents.isCrashed() && h.isVisible() && h !== hud }); must(!!t.live(), 'crashed controls come back while recording goes on')
    t.windows().recorder.webContents.forcefullyCrashRenderer(); await sent(2, 'a crashed recorder keeps the recording')
    await begin('Disk'); t.live().out.destroy(Object.assign(new Error('no space'), { code: 'ENOSPC' })); await sent(3, 'a write error keeps the recording')
    await begin('Again')
    const { uIOhook } = require('uiohook-napi'), watching = uIOhook.listenerCount('mouseup') > 0 // needs permission on a Mac
    if (process.platform === 'win32' || watching) { uIOhook.emit('mousedown', { x: 200, y: 200, button: 1 }); await sleep(400); uIOhook.emit('mouseup', { x: 500, y: 420, button: 1 }) }
    t.finish(); await sent(4, 'recording works again after all that')
    if (process.platform === 'win32' || watching) { const drag = finished[3].events.find((e) => e.x2 !== undefined); must(drag && drag.x2 > drag.x && drag.y2 > drag.y && drag.end > drag.t, 'a drag keeps where it ended') }
    await until('reports', () => problems.length >= 3); must(true, `reports: ${problems.map((p) => p.message).join(' | ')}`)
    must(!JSON.stringify(problems).includes(require('node:os').userInfo().username), 'reports leave out the account name')
    await begin('Killed'); await sleep(6000); log('KILL'); process.kill(process.pid, 'SIGKILL')
  } catch (e) { log('FAIL', e.stack); app.exit(1) }
}
