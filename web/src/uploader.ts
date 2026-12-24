import { api, ApiError } from './api'

const CHUNK = 8 * 1024 * 1024
export type Crop = { x: number; y: number; w: number; h: number }

/** Sends a recording while it is still being made. The server checks every offset, so retries are safe. */
export class Uploader {
  id = ''
  private pending: Blob[] = []
  private offset = 0
  private closed = false
  private wake: (() => void) | null = null
  private abort = new AbortController()
  readonly done: Promise<void>
  total = 0
  sent = 0
  onprogress: () => void = () => {}

  constructor(private ready: Promise<{ id: string }>) {
    this.done = this.pump()
    this.done.catch(() => {})
  }

  static start(title: string, source: 'web' | 'upload') {
    return new Uploader(api<{ id: string }>('/recordings', { json: { title, source } }))
  }

  add(blob: Blob) {
    if (!blob.size) return
    this.pending.push(blob)
    this.total += blob.size
    this.wake?.()
  }

  close() { this.closed = true; this.wake?.() }

  async cancel() {
    this.closed = true
    this.abort.abort()
    this.wake?.()
    const { id } = await this.ready
    await api(`/recordings/${id}`, { method: 'DELETE' })
  }

  private async pump() {
    this.id = (await this.ready).id
    let base = 0 // absolute position of the first pending byte
    for (;;) {
      if (this.abort.signal.aborted) return
      if (!this.pending.length) {
        if (this.closed) return
        await new Promise<void>((r) => { this.wake = r })
        this.wake = null
        continue
      }
      const joined = new Blob(this.pending)
      const chunk = joined.slice(this.offset - base, this.offset - base + CHUNK)
      await this.send(chunk)
      if (this.abort.signal.aborted) return
      this.sent = this.offset
      const rest = joined.slice(this.offset - base)
      // Anything added while sending sits behind the blobs that made up `joined`.
      this.pending = [...(rest.size ? [rest] : []), ...this.pending.slice(this.countIn(joined.size))]
      base = this.offset
      this.onprogress()
    }
  }

  private countIn(size: number) {
    let n = 0
    for (let sum = 0; n < this.pending.length && sum < size; n++) sum += this.pending[n].size
    return n
  }

  private async send(chunk: Blob) {
    for (let attempt = 0; ; attempt++) {
      try {
        const r = await api<{ offset: number }>(`/recordings/${this.id}/upload?offset=${this.offset}`, { method: 'PUT', body: chunk, signal: this.abort.signal })
        this.offset = r.offset
        return
      } catch (e) {
        if (this.abort.signal.aborted) return
        const err = e as ApiError
        const at = (err.detail as { offset?: number } | undefined)?.offset
        if (err.status === 409 && at !== undefined && at > this.offset && at <= this.offset + chunk.size) {
          this.offset = at // the last try did arrive; only its reply was lost
          return
        }
        if ((err.status >= 400 && err.status < 500 && err.status !== 429) || attempt >= 12) throw e
        await new Promise((r) => setTimeout(r, Math.min(15000, 800 * 2 ** attempt)))
      }
    }
  }

  async finish(crop: Crop | null, duration?: number) {
    this.close()
    await this.done
    await api(`/recordings/${this.id}/finish`, { json: { crop, duration, events: [] } })
    return this.id
  }
}
