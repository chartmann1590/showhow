'use strict'
const fs = require('node:fs/promises')

const CHUNK = 8 * 1024 * 1024
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

class HttpError extends Error {
  constructor(message, status, detail) { super(message); this.status = status; this.detail = detail }
}

/** Tidy what someone typed into a server address. HTTPS unless they clearly asked otherwise. */
function serverAddress(text) {
  let s = String(text).trim()
  if (!s) throw new Error('Enter the address of your Showhow server.')
  if (!/^https?:\/\//i.test(s)) s = (/^(localhost|127\.0\.0\.1)([:/]|$)/i.test(s) ? 'http://' : 'https://') + s
  let u
  try { u = new URL(s) } catch { throw new Error("That address doesn't look right.") }
  if (u.username || u.password) throw new Error("Leave sign-in details out of the address.")
  return u.origin
}

class Api {
  constructor(fetch, server, token) { Object.assign(this, { fetch, server, token }) }

  async call(path, { method, json, body } = {}) {
    const headers = {}
    if (this.token) headers.Authorization = `Bearer ${this.token}`
    if (json !== undefined) headers['Content-Type'] = 'application/json'
    let res
    try {
      res = await this.fetch(`${this.server}/api${path}`, { method: method || (json !== undefined ? 'POST' : 'GET'), headers, body: json !== undefined ? JSON.stringify(json) : body, credentials: 'omit' })
    } catch { throw new HttpError("Can't reach the server.", 0) }
    const data = await res.json().catch(() => null)
    if (!res.ok || data === null) {
      const d = data && data.detail
      throw new HttpError(typeof d === 'string' ? d : (d && d.message) || (res.ok ? "That address isn't a Showhow server." : `The server replied with an error (${res.status}).`), res.ok ? 502 : res.status, d)
    }
    return data
  }

  /** Upload a finished file in chunks, picking up where an earlier try stopped. */
  async upload(id, file, onProgress, retries = 6) {
    let { offset, status } = await this.call(`/recordings/${id}/upload`)
    if (status !== 'uploading') return
    const { size } = await fs.stat(file)
    const handle = await fs.open(file)
    try {
      let fails = 0
      while (offset < size) {
        const buf = Buffer.alloc(Math.min(CHUNK, size - offset))
        await handle.read(buf, 0, buf.length, offset)
        try {
          offset = (await this.call(`/recordings/${id}/upload?offset=${offset}`, { method: 'PUT', body: buf })).offset
          fails = 0
        } catch (e) {
          if (e.status === 409 && Number.isInteger(e.detail && e.detail.offset)) offset = e.detail.offset
          else if (e.status >= 400 && e.status < 500 && e.status !== 429) throw e
          if (++fails > retries) throw e
          await sleep(Math.min(20000, 1000 * 2 ** fails))
        }
        onProgress(offset / size)
      }
    } finally { await handle.close() }
  }
}

module.exports = { Api, HttpError, serverAddress }
