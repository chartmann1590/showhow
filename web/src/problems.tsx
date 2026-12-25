import { Component, type ReactNode } from 'react'
import { version } from '../package.json'
import { Logo } from './ui'

const told = new Set<string>()

/** Tell this Showhow server that something broke. The server removes names, addresses and keys. */
export function reportProblem(message: string, error?: unknown) {
  const detail = error instanceof Error ? error.stack || error.message : String(error ?? '')
  if (told.has(message + detail) || told.size > 5) return
  told.add(message + detail)
  const browser = navigator.userAgent.slice(0, 200)
  fetch('/api/problems', { method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive: true, body: JSON.stringify({ app: 'web', version, system: browser, message: message.slice(0, 300), detail: detail.slice(0, 4000) }) }).catch(() => {})
}

export function watchForProblems() {
  addEventListener('error', (e) => { if (e.error) reportProblem(`${e.error.name}: ${e.error.message}`, e.error) })
  addEventListener('unhandledrejection', (e) => {
    const r = e.reason
    if (r instanceof Error && !['ApiError', 'AbortError', 'NotAllowedError'].includes(r.name)) reportProblem(`${r.name}: ${r.message}`, r)
  })
}

export class Safety extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false }
  static getDerivedStateFromError() { return { broken: true } }
  componentDidCatch(error: Error) { reportProblem(`${error.name}: ${error.message}`, error) }
  render() {
    if (!this.state.broken) return this.props.children
    return <div className="center-page"><Logo /><p>This page stopped working. Your guides are safe.</p><button type="button" className="btn" onClick={() => location.reload()}>Reload</button></div>
  }
}
