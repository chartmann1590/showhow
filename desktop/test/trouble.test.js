'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { Problems, clean } = require('../src/problems')
const { keep, recover } = require('../src/recovery')
const { newer } = require('../src/update')

const folder = () => fs.mkdtempSync(path.join(os.tmpdir(), 'showhow-'))
const ID = '11111111-2222-3333-4444-555555555555'

test('reports leave out names, addresses and keys', () => {
  const s = clean(`Error at C:\\Users\\Jo Smith\\app\\main.js jo@example.com https://my.server.example/api?x=1 ${'k'.repeat(40)} /Users/jo/x`, 'C:\\Users\\Jo Smith')
  assert.equal(s, 'Error at ~\\app\\main.js [email] [address] [key] /Users/someone/x')
})
test('a problem waits until the server can be reached, and is sent once', async () => {
  const d = folder(), sent = []
  let online = false
  const make = () => new Problems({ log: path.join(d, 'log'), queue: path.join(d, 'q'), version: '1.0', allowed: () => true, send: async (p) => { if (!online) throw new Error('offline'); sent.push(p.message) } })
  const p = make(); p.report('It broke', new Error('why')); p.report('It broke too')
  await new Promise((r) => setTimeout(r, 20))
  assert.equal(sent.length, 0)
  online = true
  const later = make() // the app was started again
  await later.flush(); await later.flush()
  assert.deepEqual(sent, ['It broke', 'It broke too'])
  assert.match(fs.readFileSync(path.join(d, 'log'), 'utf8'), /It broke/)
})
test('nothing is sent when reports are off, or refused reports stay stuck', async () => {
  const d = folder(); let calls = 0
  const off = new Problems({ log: path.join(d, 'l'), queue: path.join(d, 'q'), version: '1', allowed: () => false, send: async () => { calls++ } })
  off.report('x'); await off.flush(); assert.equal(calls, 0)
  const no = new Problems({ log: path.join(d, 'l'), queue: path.join(d, 'q'), version: '1', allowed: () => true, send: async () => { calls++; throw Object.assign(new Error(), { status: 422 }) } })
  no.report('y'); await new Promise((r) => setTimeout(r, 20)); assert.equal(no.waiting.length, 0); assert.equal(calls, 1)
})
test('an unfinished recording comes back with its clicks and waits for a decision', () => {
  const d = folder(), other = ID.replace(/^1/, '9'), empty = ID.replace(/^1/, '8')
  fs.writeFileSync(path.join(d, `${ID}.webm`), Buffer.alloc(60000))
  keep(d, { id: ID, title: 'Slides', duration: 12.5, events: [{ type: 'click', t: 1 }], created: 5, server: 'https://a.test' })
  fs.writeFileSync(path.join(d, `${other}.webm`), Buffer.alloc(60000)) // no clicks were saved for this one
  fs.writeFileSync(path.join(d, `${empty}.webm`), Buffer.alloc(10))
  assert.deepEqual(recover(d, 'https://b.test').sort(), [ID, other])
  const j = JSON.parse(fs.readFileSync(path.join(d, `${ID}.json`)))
  assert.deepEqual([j.title, j.duration, j.events.length, j.server, j.held], ['Slides', 12.5, 1, 'https://a.test', true])
  assert.equal(JSON.parse(fs.readFileSync(path.join(d, `${other}.json`))).server, 'https://b.test')
  assert.deepEqual(fs.readdirSync(d).sort(), [`${ID}.json`, `${ID}.webm`, `${other}.json`, `${other}.webm`])
  assert.deepEqual(recover(d, ''), [])
})
test('updates are found for this kind of computer only', () => {
  const f = [{ system: 'windows', arch: 'x64', version: '1.9.0' }, { system: 'windows', arch: 'x64', version: '1.10.0' }, { system: 'mac', arch: 'arm64', version: '2.0.0' }]
  assert.equal(newer(f, '1.2.0', 'windows', 'x64'), '1.10.0')
  assert.equal(newer(f, '1.10.0', 'windows', 'x64'), ''); assert.equal(newer(f, '3.0.0', 'mac', 'arm64'), '')
  assert.equal(newer(f, '1.0.0', 'mac', 'arm64'), '2.0.0'); assert.equal(newer(f, '1.0.0', 'mac', 'x64'), ''); assert.equal(newer([], '1.0.0', 'windows', 'x64'), '')
})
