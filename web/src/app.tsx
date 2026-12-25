import { Bell, CircleDot, LogOut, MonitorDown, Settings as Cog } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router'
import { ago, api, type Notice, type Session } from './api'
import { Connect } from './pages/connect'
import { Download } from './pages/download'
import { Guide } from './pages/guide'
import { LegalLinks, Privacy, Terms } from './pages/legal'
import { Library } from './pages/library'
import { Login } from './pages/login'
import { Record } from './pages/record'
import { Settings } from './pages/settings'
import { Shared } from './pages/shared'
import { Logo, Menu, SessionContext, Spinner, useUser } from './ui'

export function App() {
  return (
    <Routes>
      <Route path="/s/:token" element={<Shared />} />
      <Route path="/privacy" element={<Privacy />} />
      <Route path="/terms" element={<Terms />} />
      <Route path="*" element={<Private />} />
    </Routes>
  )
}

function Private() {
  const [session, setSession] = useState<Session | null>(null)
  const [error, setError] = useState('')
  const loc = useLocation()
  const reload = useCallback(async () => {
    try { setSession(await api<Session>('/session')); setError('') } catch (e) { setError((e as Error).message) }
  }, [])
  useEffect(() => {
    reload()
    window.addEventListener('signed-out', reload)
    return () => window.removeEventListener('signed-out', reload)
  }, [reload])

  if (error && !session) return <div className="center-page"><Logo /><p>{error}</p><button type="button" className="btn" onClick={reload}>Try again</button></div>
  if (!session) return <div className="center-page"><Spinner /></div>
  const next = loc.pathname + loc.search
  return (
    <SessionContext.Provider value={{ session, reload }}>
      <Routes>
        <Route path="/login" element={session.user ? <Navigate to={new URLSearchParams(loc.search).get('next')?.replace(/^\/*/, '/') || '/'} replace /> : <Login />} />
        {session.user ? (
          <>
            <Route path="/connect" element={<Connect />} />
            <Route element={<Shell />}>
              <Route index element={<Library />} />
              <Route path="/record" element={<Record />} />
              <Route path="/r/:id" element={<Guide />} />
              <Route path="/download" element={<Download />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="*" element={<div className="center-page"><h1>Page not found</h1><Link className="btn" to="/">Go to your guides</Link></div>} />
            </Route>
          </>
        ) : <Route path="*" element={<Navigate to={next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`} replace />} />}
      </Routes>
    </SessionContext.Provider>
  )
}

function Shell() {
  const user = useUser()
  const navigate = useNavigate()
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="topbar">
        <div className="topbar-in">
          <Link to="/" className="home" aria-label="Showhow, your guides"><Logo /></Link>
          <nav aria-label="Main"><NavLink to="/" end>Guides</NavLink><NavLink to="/download">Desktop app</NavLink><NavLink to="/settings">Settings</NavLink></nav>
          <div className="topbar-end">
            <Bells />
            <Menu label="Your account" className="avatar" button={user.name.trim().slice(0, 1).toUpperCase()}>
              <div className="menu-head"><b>{user.name}</b><small>{user.email}</small></div>
              <Link to="/download"><MonitorDown size={17} />Desktop app</Link>
              <Link to="/settings"><Cog size={17} />Settings</Link>
              <button type="button" onClick={async () => { await api('/auth/logout', { method: 'POST' }).catch(() => {}); navigate('/'); window.dispatchEvent(new Event('signed-out')) }}><LogOut size={17} />Sign out</button>
            </Menu>
            <Link to="/record" className="btn record"><CircleDot size={18} aria-hidden /><span>Record</span></Link>
          </div>
        </div>
      </header>
      <main id="main"><Outlet /></main>
      <LegalLinks />
    </>
  )
}

function Bells() {
  const [items, setItems] = useState<Notice[]>([])
  const load = useCallback(() => { api<Notice[]>('/notifications').then(setItems).catch(() => {}) }, [])
  useEffect(() => {
    load()
    const t = setInterval(() => { if (!document.hidden) load() }, 20000)
    window.addEventListener('guide-finished', load)
    return () => { clearInterval(t); window.removeEventListener('guide-finished', load) }
  }, [load])
  const unread = items.filter((n) => !n.read).length
  return (
    <Menu label={unread ? `Notifications, ${unread} new` : 'Notifications'} className="icon-btn bell" button={<><Bell size={20} />{unread > 0 && <i>{unread > 9 ? '9+' : unread}</i>}</>}>
      <div className="menu-head row"><b>Notifications</b>
        {unread > 0 && <button type="button" className="link" onClick={() => api('/notifications/read', { method: 'POST' }).then(load)}>Mark all read</button>}
      </div>
      {!items.length && <p className="menu-empty">You'll hear here when a guide is ready.</p>}
      <div className="notices">
        {items.map((n) => (
          <Link key={n.id} to={n.recording_id ? `/r/${n.recording_id}` : n.kind === 'storage' ? '/settings#storage' : n.kind === 'problem' ? '/settings#system' : '/'} className={n.read ? 'notice' : 'notice new'} onClick={() => { if (!n.read) api('/notifications/read', { method: 'POST' }).then(load) }}>
            <b>{n.title}</b><span>{n.body}</span><small>{ago(n.created)}</small>
          </Link>
        ))}
      </div>
    </Menu>
  )
}
