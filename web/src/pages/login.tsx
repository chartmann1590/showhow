import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { api } from '../api'
import { LegalLinks } from './legal'
import { Logo, useSession, useTitle } from '../ui'

export function Login() {
  const { session, reload } = useSession()
  const [params] = useSearchParams()
  const [creating, setCreating] = useState(session.needs_setup)
  const [error, setError] = useState(params.get('error') ?? '')
  const [busy, setBusy] = useState(false)
  const signup = creating && (session.needs_setup || session.allow_signup)
  useTitle(signup ? 'Create your account' : 'Sign in')

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
    setBusy(true); setError('')
    try {
      await api(signup ? '/auth/register' : '/auth/login', { json: f })
      await reload()
    } catch (err) { setError((err as Error).message); setBusy(false) }
  }

  const next = params.get('next') ?? '/'
  return (
    <div className="login">
      <main className="login-form">
        <Logo size={34} />
        <div>
          <h1>{session.needs_setup ? 'Set up Showhow' : signup ? 'Create your account' : 'Sign in'}</h1>
          <p className="muted">{session.needs_setup ? 'Create the first account. It will be the admin.' : 'Record a task once and share exactly how it\'s done.'}</p>
        </div>
        {error && <p className="alert" role="alert">{error}</p>}
        {session.sso && <a className="btn big" href={`/api/auth/sso?next=${encodeURIComponent(next)}`}>Continue with {session.sso.name}</a>}
        {session.sso && session.password_login && <div className="or">or</div>}
        {session.password_login && (
          <form onSubmit={submit} className="stack">
            {signup && <label>Name<input name="name" autoComplete="name" required maxLength={80} autoFocus /></label>}
            <label>Email<input name="email" type="email" autoComplete="username" required autoFocus={!signup} /></label>
            <label>Password<input name="password" type="password" autoComplete={signup ? 'new-password' : 'current-password'} required minLength={signup ? 10 : 1} />
              {signup && <small>10 characters or more</small>}</label>
            <button className="btn primary big" disabled={busy}>{busy ? 'One moment' : signup ? 'Create account' : 'Sign in'}</button>
          </form>
        )}
        {session.allow_signup && !session.needs_setup && session.password_login && (
          <button type="button" className="link" onClick={() => { setCreating(!creating); setError('') }}>{signup ? 'I already have an account' : 'Create an account'}</button>
        )}
        <LegalLinks />
      </main>
      <aside className="login-art" aria-hidden="true"><Demo /></aside>
    </div>
  )
}

/** A small guide that plays itself: the pointer clicks, and each click becomes a written step. */
function Demo() {
  return (
    <div className="demo">
      <div className="demo-screen">
        <div className="demo-bar"><i /><i /><i /></div>
        <div className="demo-app">
          <div className="demo-side"><b /><b /><b /><b /></div>
          <div className="demo-main"><b className="w60" /><div className="demo-chart"><i /><i /><i /><i /><i /></div><b className="w80" /><b className="w40" /></div>
          <span className="demo-btn" />
        </div>
        <span className="demo-click c1" /><span className="demo-click c2" /><span className="demo-click c3" />
        <svg className="demo-cursor" viewBox="0 0 24 24" width="26" height="26"><path d="M5 3v16l4.6-4.4H16z" fill="#12171f" stroke="#fff" strokeWidth="1.6" strokeLinejoin="round" /></svg>
      </div>
      <ol className="demo-steps">
        <li className="d1"><span>1</span>Open the Reports page</li>
        <li className="d2"><span>2</span>Pick the quarter to chart</li>
        <li className="d3"><span>3</span>Select Export to share it</li>
      </ol>
    </div>
  )
}
