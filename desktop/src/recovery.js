'use strict'
// A recording is written to disk as it happens. While it runs, a small .live file beside it holds its clicks, so that
// nothing is lost when the app or the computer stops in the middle.
const fs = require('node:fs')
const path = require('node:path')

const ID = /^[0-9a-f-]{36}$/

function keep(dir, job) {
  const tmp = path.join(dir, `${job.id}.live.tmp`)
  fs.writeFileSync(tmp, JSON.stringify(job))
  fs.renameSync(tmp, path.join(dir, `${job.id}.live`))
}

/** Recordings that were never finished, turned into ones that can be sent. They wait for the person to decide. */
function recover(dir, server) {
  const found = []
  if (!fs.existsSync(dir)) return found
  for (const n of fs.readdirSync(dir)) {
    const id = n.endsWith('.webm') && n.slice(0, -5)
    if (!id || !ID.test(id) || fs.existsSync(path.join(dir, `${id}.json`))) continue
    const video = path.join(dir, n), live = path.join(dir, `${id}.live`)
    const { size, mtimeMs } = fs.statSync(video)
    let was = {}
    try { was = JSON.parse(fs.readFileSync(live, 'utf8')) } catch { /* the video alone still makes a guide */ }
    if (size < 50000) { fs.rmSync(video, { force: true }); fs.rmSync(live, { force: true }); continue }
    const job = { id, title: was.title || '', duration: was.duration || undefined, events: was.events || [], created: was.created || mtimeMs, server: was.server || server, held: true }
    fs.writeFileSync(path.join(dir, `${id}.json`), JSON.stringify(job))
    fs.rmSync(live, { force: true })
    found.push(id)
  }
  return found
}

module.exports = { keep, recover }
