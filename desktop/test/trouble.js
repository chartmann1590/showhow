'use strict'
// Runs trouble.driver.js in the real app: once to break things, and once more after the app was killed.
const { spawnSync } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const out = process.env.SHOWHOW_TEST || fs.mkdtempSync(path.join(os.tmpdir(), 'showhow-'))
const profile = path.join(out, 'profile')
fs.mkdirSync(profile, { recursive: true })
for (const [SCENE, ...args] of [['break'], ['after', '--hidden']]) {
  const r = spawnSync(require('electron'), [path.join(__dirname, '..'), ...args], { timeout: 120000, encoding: 'utf8', env: { ...process.env, SCENE, SHOWHOW_TEST: out, SHOWHOW_PROFILE: profile, SHOWHOW_TEST_DRIVER: path.join(__dirname, 'trouble.driver.js') } })
  if (r.error || (SCENE === 'after' && r.status)) console.log(String(r.error || ''), r.stdout, r.stderr)
}
const read = (f) => { try { return fs.readFileSync(f, 'utf8') } catch { return '' } }
const result = read(path.join(out, 'result.txt'))
console.log(result)
if (/FAIL/.test(result) || !/DONE/.test(result)) { console.log(read(path.join(profile, 'showhow.log'))); console.log(`Screenshots are in ${out}`); process.exit(1) }
