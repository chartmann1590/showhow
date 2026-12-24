'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { InputLog } = require('../src/input')
const { Api, serverAddress } = require('../src/api')

const log = (mac = false) => { const l = new InputLog({ mac, now: () => l.t, locate: (x, y) => (x < 0 ? null : { x: x / 100, y: y / 100 }) }); l.t = 0; return l }

test('typing is kept as a time span and never as characters', () => {
  const l = log()
  for (const [t, keycode] of [[1000, 30], [1200, 31], [1400, 32], [9000, 33]]) { l.t = t; l.key({ keycode }) }
  assert.deepEqual(l.events, [{ type: 'typing', t: 1, end: 1.4 }, { type: 'typing', t: 9, end: 9 }])
})
test('shortcuts are named, AltGr text is not a shortcut', () => {
  const l = log()
  l.key({ keycode: 31, ctrlKey: true })
  l.key({ keycode: 18, ctrlKey: true, altKey: true })
  l.key({ keycode: 28 })
  assert.deepEqual(l.events.map((e) => e.keys || e.type), ['Ctrl+S', 'typing', 'Enter'])
  const m = log(true); m.key({ keycode: 46, metaKey: true }); assert.equal(m.events[0].keys, 'Cmd+C')
})
test('clicks outside the recorded area and while paused are ignored', () => {
  const l = log(); l.mouse({ x: 50, y: 25, button: 1 }); l.mouse({ x: -5, y: 0, button: 1 }); l.t = null; l.mouse({ x: 1, y: 1, button: 1 })
  assert.deepEqual(l.events, [{ type: 'click', t: 0, x: 0.5, y: 0.25, button: 'left' }])
})
test('server addresses', () => {
  assert.equal(serverAddress(' showhow.example.com/r/1 '), 'https://showhow.example.com')
  assert.equal(serverAddress('localhost:8080'), 'http://localhost:8080')
  for (const bad of ['', 'https://', 'https://user:pw@host']) assert.throws(() => serverAddress(bad))
})
test('uploads resume and survive a lost reply', async () => {
  const f = path.join(os.tmpdir(), `showhow-${process.pid}.bin`), data = Buffer.alloc(20 * 1024 * 1024, 7)
  fs.writeFileSync(f, data)
  let got = 1000, dropped = false // an earlier try already sent 1000 bytes
  const fetch = async (url, o) => {
    const reply = (status, body) => ({ ok: status < 400, status, json: async () => body })
    if (!o.method || o.method === 'GET') return reply(200, { offset: got, status: 'uploading' })
    const offset = Number(new URL(url).searchParams.get('offset'))
    if (offset !== got) return reply(409, { detail: { offset: got } })
    got += o.body.length
    if (!dropped) { dropped = true; throw new Error('connection lost after the server saved it') }
    return reply(200, { offset: got })
  }
  let last = 0
  await new Api(fetch, 'https://x.test', 't').upload('a', f, (p) => { last = p })
  fs.rmSync(f)
  assert.equal(got, data.length); assert.equal(last, 1)
})
