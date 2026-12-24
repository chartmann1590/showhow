'use strict'
// Keeps a small log on this computer, and tells the person's own Showhow server when something breaks.
const fs = require('node:fs')
const os = require('node:os')

const LOG_LIMIT = 512 * 1024
const KEEP = 20

/** Remove what could identify someone: their folder, email addresses, web addresses and long keys. */
function clean(text, home = os.homedir()) {
  let s = String(text ?? '')
  for (const h of new Set([home, home.replaceAll('\\', '/'), home.replaceAll('\\', '%5C')])) if (h.length > 3) s = s.replaceAll(h, '~')
  return s.replace(/(users|home)([\\/]+)[^\\/\s:"']+/gi, '$1$2someone').replace(/[\w.+-]+@[\w-]+\.[\w.-]+/g, '[email]').replace(/\b(https?|wss?):\/\/[^\s"')]+/gi, '[address]').replace(/\b[\w-]{32,}\b/g, '[key]')
}

class Problems {
  /** @param {{log: string, queue: string, version: string, send: (p: object) => Promise<any>, allowed: () => boolean}} o */
  constructor(o) {
    Object.assign(this, o)
    this.waiting = []
    this.busy = false
    try { const q = JSON.parse(fs.readFileSync(this.queue, 'utf8')); if (Array.isArray(q)) this.waiting = q.slice(-KEEP) } catch { /* nothing waiting */ }
  }

  note(text) {
    try {
      if (fs.existsSync(this.log) && fs.statSync(this.log).size > LOG_LIMIT) fs.renameSync(this.log, `${this.log}.old`)
      fs.appendFileSync(this.log, `${new Date().toISOString()} ${text}\n`)
    } catch { /* a full disk must not stop the app */ }
  }

  report(message, error) {
    const detail = error ? error.stack || error.message || String(error) : ''
    this.note(`${message} ${detail}`)
    if (!this.allowed()) return
    const p = { app: 'desktop', version: this.version, system: `${os.type()} ${os.release()} ${os.arch()}`, message: clean(message).slice(0, 300), detail: clean(detail).slice(0, 4000) }
    if (this.waiting.some((w) => w.message === p.message && w.detail === p.detail)) return
    this.waiting = [...this.waiting, p].slice(-KEEP)
    this.save()
    this.flush()
  }

  save() { try { fs.writeFileSync(this.queue, JSON.stringify(this.waiting), { mode: 0o600 }) } catch { /* sent from memory instead */ } }

  async flush() {
    if (this.busy) return
    this.busy = true
    try {
      while (this.waiting.length && this.allowed()) {
        const p = this.waiting[0]
        try { await this.send(p) } catch (e) { if (!(e.status >= 400 && e.status < 500 && ![401, 408, 429].includes(e.status))) break } // refused for good
        this.waiting = this.waiting.filter((w) => w !== p)
        this.save()
      }
    } finally { this.busy = false }
  }
}

module.exports = { Problems, clean }
