'use strict'
// Breaks a real recording in every way we know of, against a pretend server. Start it with SHOWHOW_TEST=<folder>,
// SHOWHOW_TEST_DRIVER=../test/trouble.driver.js and SHOWHOW_PROFILE=<empty folder>, first with SCENE=break, then SCENE=after.
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')
const { app, shell, screen, desktopCapturer, BrowserWindow } = require('electron')
const { bringInFront, viewedRemotely } = require('../src/windowrect')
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
    if (u.pathname.endsWith('/finish')) { finished.push({ size: Buffer.concat(got[id]).length, video: Buffer.concat(got[id]), ...JSON.parse(body) }); return say({ ok: true }) }
    say({ ok: true })
  }).listen(0, '127.0.0.1')
  await new Promise((r) => server.once('listening', r))
  const home = () => t.windows().win
  const page = (code) => home().webContents.executeJavaScript(code)
  const shot = async (name) => { t.publish(); await sleep(500); fs.writeFileSync(path.join(out, `${name}.png`), (await home().webContents.capturePage()).toPNG()) }
  const begin = async (title) => { const s = (await t.sources()).find((x) => x.kind === 'screen'); await t.record({ sourceId: s.id, title, mic: false }); await until('recording', () => t.live()?.phase === 'live'); await until('video', () => t.live()?.bytes > 60000) }
  const sent = async (n, what) => { await until(what, () => finished.length === n); must(finished[n - 1].size > 50000 && finished[n - 1].duration > 0, `${what}: ${finished[n - 1].size >> 10} KB, ${finished[n - 1].duration.toFixed(1)} s`) }
  /** Which parts of a picture have the orange of the Finish button and the dark of the bar, where the bar is. */
  const LOOK = `(src, w, h, b) => { const c = new OffscreenCanvas(w, h), x = c.getContext('2d'); x.drawImage(src, 0, 0, w, h); const d = x.getImageData(b.x * w, b.y * h, b.w * w, b.h * h).data; let orange = 0, dark = 0, light = 0; if (!d.some((v, i) => i % 4 === 3 && v)) return null; for (let i = 0; i < d.length; i += 4) light += d[i] + d[i + 1] + d[i + 2]; for (let i = 0; i < d.length; i += 4) { if (d[i] > 170 && d[i + 1] < 110 && d[i + 2] < 70) orange++; if (Math.abs(d[i] - 18) < 14 && Math.abs(d[i + 1] - 23) < 14 && Math.abs(d[i + 2] - 31) < 14) dark++ } return { orange: orange / (d.length / 4), dark: dark / (d.length / 4), light: Math.round(light / (d.length / 4) / 3) } }`
  const lens = new BrowserWindow({ show: false, webPreferences: { backgroundThrottling: false } })
  await lens.loadURL('about:blank')
  const spot = () => { const b = t.windows().hud.getBounds(), d = screen.getAllDisplays().find((q) => q.id === t.live().display); return { b: { x: (b.x - d.bounds.x) / d.bounds.width, y: (b.y - d.bounds.y) / d.bounds.height, w: b.width / d.bounds.width, h: b.height / d.bounds.height }, d } }
  /** What a remote control app would send to the other computer: a capture of the screen. */
  const seenFromAfar = async () => {
    const { b, d } = spot(), all = await desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: d.size.width, height: d.size.height } })
    const s = all.find((q) => q.display_id === String(d.id)) || all[0]
    fs.writeFileSync(path.join(out, 'afar.png'), s.thumbnail.crop({ x: Math.round(b.x * d.size.width), y: Math.round(b.y * d.size.height), width: Math.round(b.w * d.size.width), height: Math.round(b.h * d.size.height) }).toPNG())
    return lens.webContents.executeJavaScript(`(async () => { const i = new Image(); i.src = ${JSON.stringify(s.thumbnail.toDataURL())}; await i.decode(); return (${LOOK})(i, i.width, i.height, ${JSON.stringify(b)}) })()`)
  }
  /** The same spot in the finished video, `at` seconds in. */
  const inVideo = (video, b, at = 2) => lens.webContents.executeJavaScript(`(async () => { const v = document.createElement('video'); v.muted = true; v.src = 'data:video/webm;base64,${video.toString('base64')}'; await new Promise((r, no) => { v.onloadeddata = r; v.onerror = () => no(new Error('unreadable video')) }); await new Promise((r) => { v.onseeked = r; v.currentTime = ${at} }); for (let i = 0; i < 50; i++) { const seen = (${LOOK})(v, v.videoWidth, v.videoHeight, ${JSON.stringify(b)}); if (seen) return { size: v.videoWidth + 'x' + v.videoHeight, tries: i, ...seen }; await new Promise((r) => setTimeout(r, 100)) } throw new Error('the video never showed a picture') })()`)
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

    // Someone controls this computer from another one
    await page("app.settings({ remote: true })"); await begin('From afar'); await sleep(2500)
    const where = spot().b, afar = await seenFromAfar()
    must(afar.orange > 0.08, `the controls can be seen from another computer (${JSON.stringify(afar)})`)
    t.finish(); await sent(1, 'recorded from another computer')
    const kept = await inVideo(finished[0].video, where)
    must(kept.orange < 0.01 && kept.dark > 0.6, `and they are covered in the video (${JSON.stringify(kept)})`)
    await page("app.settings({ remote: false })")

    await begin('Normal')
    if (process.platform === 'win32' && !(await viewedRemotely())) { const now = await seenFromAfar(); must(now.orange < 0.01, `otherwise the controls stay out of captures (${JSON.stringify(now)})`) } else log('note', 'someone is connected, or not Windows: hidden controls not checked')
    await page("app.settings({ remote: true })"); await until('visible again', async () => (await seenFromAfar()).orange > 0.08); must(true, 'controls appear when someone connects during a recording'); await page("app.settings({ remote: false })")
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
    await page("document.getElementById('now-finish').click()"); big.destroy(); await sent(2, 'finished from the main window')

    await page("app.settings({ remote: true })"); await begin('Dragged'); { const h = t.windows().hud, b = h.getBounds(); h.setBounds({ ...b, y: b.y - 200 }); await sleep(300); h.webContents.forcefullyCrashRenderer(); await until('new controls', () => { const n = t.windows().hud; return n && n !== h && !n.isDestroyed() && n.isVisible() }) }
    await sleep(4000); const back = spot().b; must((await seenFromAfar()).orange > 0.08, 'controls that crashed come back for remote viewers'); const length = (Date.now() - t.live().startedAt) / 1000 - 1; t.finish(); await sent(3, 'recorded with new controls')
    const after = await inVideo(finished[2].video, back, length); must(after.orange < 0.01 && after.dark > 0.6, `and the new ones are covered too (${JSON.stringify(after)})`)
    await page("app.settings({ remote: false })")

    await begin('Controls crash'); t.windows().hud.webContents.forcefullyCrashRenderer()
    await until('new controls', () => { const h = t.windows().hud; return h && !h.isDestroyed() && !h.webContents.isCrashed() && h.isVisible() && h !== hud }); must(!!t.live(), 'crashed controls come back while recording goes on')
    t.windows().recorder.webContents.forcefullyCrashRenderer(); await sent(4, 'a crashed recorder keeps the recording')
    await begin('Disk'); t.live().out.destroy(Object.assign(new Error('no space'), { code: 'ENOSPC' })); await sent(5, 'a write error keeps the recording')
    await begin('Again')
    const { uIOhook } = require('uiohook-napi'), watching = uIOhook.listenerCount('mouseup') > 0 // needs permission on a Mac
    if (process.platform === 'win32' || watching) { uIOhook.emit('mousedown', { x: 200, y: 200, button: 1 }); await sleep(400); uIOhook.emit('mouseup', { x: 500, y: 420, button: 1 }) }
    t.finish(); await sent(6, 'recording works again after all that')
    if (process.platform === 'win32' || watching) { const drag = finished[5].events.find((e) => e.x2 !== undefined); must(drag && drag.x2 > drag.x && drag.y2 > drag.y && drag.end > drag.t, 'a drag keeps where it ended') }
    await until('reports', () => problems.length >= 4); must(true, `reports: ${problems.map((p) => p.message).join(' | ')}`)
    must(!JSON.stringify(problems).includes(require('node:os').userInfo().username), 'reports leave out the account name')
    await begin('Killed'); await sleep(6000); log('KILL'); process.kill(process.pid, 'SIGKILL')
  } catch (e) { log('FAIL', e.stack); app.exit(1) }
}
