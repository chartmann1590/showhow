export type User = { id: number; email: string; name: string; role: 'admin' | 'member'; has_password: boolean; sso: boolean; disabled: boolean; email_notify: boolean }
export type Session = { user: User | null; needs_setup: boolean; allow_signup: boolean; password_login: boolean; email_available: boolean; youtube: boolean; sso: { name: string } | null }
export type Status = 'uploading' | 'queued' | 'processing' | 'ready' | 'failed'
export type Origin = { url: string; title: string; channel: string }
export type Summary = {
  id: string; title: string; status: Status; stage: string; progress: number; error: string | null
  source: 'web' | 'desktop' | 'upload' | 'youtube'; origin: Origin | null; duration: number | null; created: number; updated: number
  steps: number | null; shared: boolean; poster: boolean; eta: number | null
}
export type Step = {
  id: string; section?: string; title: string; instruction: string; result: string; tip: string; caption: string
  start: number | null; end: number | null; shot: string | null; shot_t: number | null
  marker: [number, number] | null; box: [number, number, number, number] | null
}
export type Doc = { title: string; summary: string; purpose: string; outcome: string; prerequisites: string[]; apps: string[]; steps: Step[] }
export type Cue = { start: number; end: number; text: string; n: number }
export type Recording = Summary & {
  doc: Doc | null; rev: number; video_rev: number; share_token: string | null; width: number; height: number
  cues: Cue[]; transcript: { start: number; end: number; text: string }[]
}
export type Notice = { id: number; recording_id: string | null; kind: string; title: string; body: string; read: number; created: number }

export class ApiError extends Error {
  constructor(message: string, public status: number, public detail?: unknown) { super(message); this.name = 'ApiError' }
}

export async function api<T>(path: string, options: { method?: string; json?: unknown; body?: Blob; signal?: AbortSignal } = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch('/api' + path, {
      method: options.method ?? (options.json !== undefined ? 'POST' : 'GET'),
      headers: options.json !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
      signal: options.signal,
    })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError("Can't reach the server. Check your connection.", 0)
  }
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const d = data?.detail
    const message = typeof d === 'string' ? d : Array.isArray(d) ? fieldError(d[0]) : (d?.message ?? `Something went wrong (${res.status}).`)
    if (res.status === 401 && path !== '/auth/login') window.dispatchEvent(new Event('signed-out'))
    throw new ApiError(message, res.status, d)
  }
  return data as T
}

function fieldError(e: { loc?: (string | number)[]; type?: string; ctx?: { min_length?: number } }): string {
  const field = String(e?.loc?.at(-1) ?? 'value').replaceAll('_', ' ')
  if (field === 'password' || field === 'new') return `Use at least ${e.ctx?.min_length ?? 10} characters for the password.`
  if (field === 'email') return 'Enter a valid email address.'
  return e?.type === 'string_too_short' ? `Fill in the ${field}.` : `Check the ${field} and try again.`
}

export const clock = (t: number) => {
  const s = Math.max(0, Math.floor(t))
  const mm = Math.floor(s / 60) % 60, ss = String(s % 60).padStart(2, '0')
  return s >= 3600 ? `${Math.floor(s / 3600)}:${String(mm).padStart(2, '0')}:${ss}` : `${mm}:${ss}`
}

export const ago = (unix: number) => {
  const s = Date.now() / 1000 - unix
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} hr ago`
  if (s < 604800) return `${Math.floor(s / 86400)} day${s < 172800 ? '' : 's'} ago`
  return new Date(unix * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

export const stageLabel: Record<string, string> = {
  '': 'Waiting its turn', fetching: 'Getting the video', converting: 'Preparing the video', listening: 'Listening to narration', finding: 'Finding the key moments',
  watching: 'Watching each step', writing: 'Writing the guide', captioning: 'Adding captions', rendering: 'Updating the video',
}
