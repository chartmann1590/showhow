import { MonitorCheck } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { api } from '../api'
import { Logo, Spinner, useTitle, useUser } from '../ui'

export function Connect() {
  useTitle('Connect the desktop app')
  const user = useUser()
  const [params] = useSearchParams()
  const [code, setCode] = useState((params.get('code') ?? '').toUpperCase())
  const [label, setLabel] = useState('')
  const [error, setError] = useState('')
  const [state, setState] = useState<'enter' | 'checking' | 'confirm' | 'done'>(code ? 'checking' : 'enter')

  async function check(c: string) {
    setState('checking'); setError('')
    try { setLabel((await api<{ label: string }>(`/device/${encodeURIComponent(c)}`)).label); setState('confirm') } catch (e) { setError((e as Error).message); setState('enter') }
  }
  // eslint-disable-next-line
  useEffect(() => { if (code) check(code) }, [])

  return (
    <div className="center-page">
      <Logo size={34} />
      <div className="card narrow">
        {state === 'checking' && <Spinner />}
        {state === 'enter' && (
          <form className="stack" onSubmit={(e) => { e.preventDefault(); check(code) }}>
            <h1>Connect the desktop app</h1>
            <p className="muted">Enter the code the desktop app is showing.</p>
            {error && <p className="alert" role="alert">{error}</p>}
            <label>Code<input className="code" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} placeholder="XXXX-XXXX" maxLength={9} required autoFocus autoComplete="off" /></label>
            <button className="btn primary big">Continue</button>
          </form>
        )}
        {state === 'confirm' && (
          <div className="stack">
            <h1>Connect this computer?</h1>
            <p className="muted"><b>{label}</b> will be able to add recordings as {user.email}. Only continue if the app shows this same code.</p>
            <p className="code-show">{code}</p>
            {error && <p className="alert" role="alert">{error}</p>}
            <button type="button" className="btn primary big" onClick={() => api('/device/approve', { json: { code } }).then(() => setState('done')).catch((e) => setError(e.message))}>Connect</button>
            <a className="btn big" href="/">Cancel</a>
          </div>
        )}
        {state === 'done' && <div className="stack centered"><MonitorCheck size={40} className="ok" aria-hidden /><h1>You're connected</h1><p className="muted">Go back to the desktop app. You can close this tab.</p></div>}
      </div>
    </div>
  )
}
