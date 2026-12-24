'use strict'
// Drives the real app on a virtual desktop: pair, choose an area, record real clicks and typing, upload.
const { execFile } = require('node:child_process')
const { promisify } = require('node:util')
const fs = require('node:fs')
const { app, screen } = require('electron')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
// Never block: the app has to receive each input event as it happens.
const run = promisify(execFile)
const x = (...a) => run('xdotool', a.map(String))
const out = process.env.SHOWHOW_TEST

module.exports = async (t) => {
  const shot = async (w, name) => fs.writeFileSync(`${out}/${name}.png`, (await w.webContents.capturePage()).toPNG())
  const until = async (what, fn, ms = 20000) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(150)) { const v = await fn(); if (v) return v } throw new Error(`timed out: ${what}`) }
  try {
    const { win } = t.windows()
    await sleep(3500); await shot(win, 'connect')
    const server = process.env.SHOWHOW_SERVER, me = { email: process.env.SHOWHOW_EMAIL, password: process.env.SHOWHOW_PASS }
    await t.connect(server)
    await sleep(400); await shot(win, 'pairing')
    const login = await fetch(`${server}/api/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(me) })
    const cookie = login.headers.get('set-cookie').split(';')[0]
    const ok = await fetch(`${server}/api/device/approve`, { method: 'POST', headers: { 'Content-Type': 'application/json', cookie }, body: JSON.stringify({ code: t.view().pairing.code }) })
    if (!ok.ok) throw new Error('approve failed')
    await until('connected', () => t.view().connected)
    await sleep(1800); await shot(win, 'home')
    const sources = await t.sources()
    console.log('sources', sources.map((s) => `${s.kind}:${s.name}`).join(' | '))

    // Drag out an area with the real mouse
    const { width, height } = screen.getPrimaryDisplay().bounds
    const picking = t.pickArea()
    await sleep(1500)
    const A = { x: 60, y: 60, w: 1000, h: 620 }
    await x('mousemove', A.x, A.y); await x('mousedown', 1)
    for (let i = 1; i <= 8; i++) { await x('mousemove', A.x + (A.w * i) / 8, A.y + (A.h * i) / 8); await sleep(40) }
    await run('import', ['-window', 'root', `${out}/area.png`])
    await x('mouseup', 1)
    const area = await picking
    console.log('area', JSON.stringify(area), 'expected', A.x / width, A.y / height)

    const rec = t.record({ area, title: '', mic: false })
    await sleep(1200); await shot(t.windows().hud, 'hud-count')
    await rec
    await until('recording', () => t.view().recording?.phase === 'live')
    await sleep(1500)
    const p = [[200, 150], [500, 300]]
    for (const [px, py] of p) { await x('mousemove', px, py); await sleep(300); await x('click', 1); await sleep(1200) }
    await x('type', '--delay', '70', 'Quarterly plan'); await sleep(1000)
    await x('key', 'ctrl+a'); await sleep(900)
    await shot(t.windows().hud, 'hud-live')
    await run('import', ['-window', 'root', `${out}/desktop.png`])
    const colours = Number((await run('identify', ['-format', '%k', '-crop', '900x500+100+100', `${out}/desktop.png`])).stdout)
    if (colours < 20) throw new Error('the recorded area looks blank')
    t.finish()
    await until('upload', () => t.view().guides.some((g) => ['queued', 'processing'].includes(g.status)) && !t.view().jobs.length, 40000)
    await sleep(800); await shot(t.windows().win, 'home-after')
    console.log('PASS'); app.exit(0)
  } catch (e) { console.error('FAIL', e); app.exit(1) }
}
