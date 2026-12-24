import { Copy, Laptop, MonitorDown, UserPlus } from 'lucide-react'
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation } from 'react-router'
import { ago, api, type User } from '../api'
import { disablePush, enablePush, pushEnabled, pushSupported } from '../push'
import { Confirm, Dialog, Spinner, Switch, useSession, useTitle, useToast, useUser } from '../ui'

const form = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); return Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string> }

export function Settings() {
  useTitle('Settings')
  const user = useUser()
  const tabs = ['You', 'Notifications', 'Devices', ...(user.role === 'admin' ? ['People', 'Sign-in', 'Email', 'Storage', 'System'] : [])]
  const { hash } = useLocation()
  const [tab, setTab] = useState(() => tabs.find((t) => t.toLowerCase() === location.hash.slice(1)) ?? 'You')
  // A notification can link to a section while this page is already open.
  useEffect(() => { const t = tabs.find((t) => t.toLowerCase() === hash.slice(1)); if (t) setTab(t) }, [hash]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="page settings">
      <h1>Settings</h1>
      <div className="settings-cols">
        <nav aria-label="Settings sections">{tabs.map((t) => <button key={t} type="button" aria-current={t === tab ? 'page' : undefined} onClick={() => { setTab(t); history.replaceState(null, '', `#${t.toLowerCase()}`) }}>{t}</button>)}</nav>
        <section>{{ You: <You />, Notifications: <Notifications />, Devices: <Devices />, People: <People />, 'Sign-in': <SignIn />, Email: <EmailSetup />, Storage: <Storage />, System: <><System /><Problems /></> }[tab]}</section>
      </div>
    </div>
  )
}

function You() {
  const user = useUser()
  const { reload } = useSession()
  const toast = useToast()
  const [leaving, setLeaving] = useState(false)
  return (
    <>
      <form className="card stack" onSubmit={async (e) => { try { await api('/me', { method: 'PATCH', json: form(e) }); await reload(); toast('Saved') } catch (x) { toast((x as Error).message, true) } }}>
        <h2>Profile</h2>
        <label>Name<input name="name" defaultValue={user.name} required maxLength={80} /><small>Shown on the guides you export and share</small></label>
        <label>Email<input value={user.email} disabled /></label>
        <div><button className="btn primary">Save</button></div>
      </form>
      <form className="card stack" onSubmit={async (e) => { const el = e.currentTarget; const f = form(e); try { await api('/me/password', { json: f }); el.reset(); await reload(); toast('Password changed. Other devices were signed out.') } catch (x) { toast((x as Error).message, true) } }}>
        <h2>{user.has_password ? 'Change password' : 'Add a password'}</h2>
        {user.has_password && <label>Current password<input name="current" type="password" autoComplete="current-password" required /></label>}
        <label>New password<input name="new" type="password" autoComplete="new-password" minLength={10} required /><small>10 characters or more</small></label>
        <div><button className="btn">{user.has_password ? 'Change password' : 'Add password'}</button></div>
      </form>
      <div className="card stack">
        <h2>Delete account</h2>
        <p className="muted">Permanently deletes your account, recordings, guides and share links.</p>
        <div><button type="button" className="btn danger-text" onClick={() => setLeaving(true)}>Delete account</button></div>
      </div>
      {leaving && <Confirm title="Delete your account?" body="Every recording and guide you made will be deleted right away. This can't be undone." action="Delete account" onClose={() => setLeaving(false)}
        onConfirm={async () => { await api('/me', { method: 'DELETE' }); location.href = '/' }} />}
    </>
  )
}

function Notifications() {
  const toast = useToast()
  const [on, setOn] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { pushEnabled().then(setOn) }, [])
  const ios = /iPhone|iPad/.test(navigator.userAgent) && !matchMedia('(display-mode: standalone)').matches
  return (
    <>
    <div className="card stack">
      <h2>Notifications on this device</h2>
      {!pushSupported() ? <p className="muted">{ios ? 'Add Showhow to your Home Screen from the Share menu, then open it from there to turn on notifications.' : 'This browser can\'t receive notifications.'}</p> : on === null ? <Spinner /> : (
        <>
          <Switch label="Tell me when a guide is ready" hint="Works even when Showhow is closed" checked={on} disabled={busy} onChange={async (v) => {
            setBusy(true)
            try { await (v ? enablePush() : disablePush()); setOn(v) } catch (e) { toast((e as Error).message, true) }
            setBusy(false)
          }} />
          {on && <div><button type="button" className="btn" onClick={() => api('/push/test', { method: 'POST' }).then(() => toast('Test sent')).catch((e) => toast(e.message, true))}>Send a test</button></div>}
        </>
      )}
    </div>
    <EmailChoice />
    </>
  )
}

function EmailChoice() {
  const user = useUser()
  const { session, reload } = useSession()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const run = async (work: () => Promise<unknown>) => { setBusy(true); try { await work() } catch (e) { toast((e as Error).message, true) } setBusy(false) }
  return (
    <div className="card stack">
      <h2>Email</h2>
      {!session?.email_available ? <p className="muted">{user.role === 'admin' ? 'Connect a Google account under Settings, Email to let people turn this on.' : 'Email isn\'t set up on this server. Ask an admin to turn it on.'}</p> : (
        <>
          <Switch label="Email me when a guide is ready" hint={`Sent to ${user.email}`} checked={user.email_notify} disabled={busy} onChange={(on) => run(async () => { await api('/me/email-notifications', { method: 'PUT', json: { on } }); await reload() })} />
          {user.email_notify && <div><button type="button" className="btn" disabled={busy} onClick={() => run(async () => { const r = await api<{ sent_to: string }>('/me/email-notifications/test', { method: 'POST' }); toast(`Test sent to ${r.sent_to}`) })}>{busy ? 'Sending' : 'Send a test'}</button></div>}
        </>
      )}
    </div>
  )
}

type Mail = { enabled: boolean; url: string; script: string }
function EmailSetup() {
  const { reload } = useSession()
  const toast = useToast()
  const [m, setM] = useState<Mail | null>(null)
  useEffect(() => { api<Mail>('/admin/email').then(setM).catch((e) => toast(e.message, true)) }, [toast])
  if (!m) return <Spinner />
  return (
    <form className="card stack" onSubmit={async (e) => {
      e.preventDefault()
      try { setM(await api<Mail>('/admin/email', { method: 'PUT', json: { enabled: m.enabled, url: m.url } })); await reload(); toast('Saved') } catch (x) { toast((x as Error).message, true) }
    }}>
      <h2>Email through Google</h2>
      <p className="muted">A small script in your Google account sends the emails, so you don't need a mail server. They come from the account that owns the script.</p>
      <ol className="setup">
        <li>Copy the script. It contains a private key, so don't share it.<div><button type="button" className="btn" onClick={() => navigator.clipboard.writeText(m.script).then(() => toast('Script copied'), () => toast('Copying is blocked here. Open Showhow over HTTPS and try again.', true))}><Copy size={17} aria-hidden />Copy script</button></div></li>
        <li>Open <a href="https://script.google.com/create" target="_blank" rel="noreferrer">a new Apps Script project</a>, replace everything in it with the script, and save.</li>
        <li>Choose <b>Deploy</b>, <b>New deployment</b>, <b>Web app</b>. Set <b>Execute as</b> to <b>Me</b> and <b>Who has access</b> to <b>Anyone</b>, then approve access.</li>
        <li>Paste the web app URL below.</li>
      </ol>
      <label>Web app URL<input value={m.url} onChange={(e) => setM({ ...m, url: e.target.value })} placeholder="https://script.google.com/macros/s/.../exec" autoComplete="off" /></label>
      <Switch label="Let people turn on email notifications" hint="Each person chooses for themselves in Notifications" checked={m.enabled} onChange={(v) => setM({ ...m, enabled: v })} />
      <div><button className="btn primary">Save</button></div>
    </form>
  )
}

type Store = {
  free: number; total: number; level: 'fine' | 'low' | 'critical'; low: number; usage: Record<'videos' | 'pictures' | 'exports' | 'apps', number>
  guides: number; copied: number; away: number; doing: string; last: number | null; trouble: string; drive_space: { used: number; total: number | null } | null
  enabled: boolean; url: string; offload: boolean; script: string; manifest: string
}
const size = (n: number) => (n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${Math.round(n / 2 ** 20)} MB`)

function Storage() {
  const toast = useToast()
  const [s, setS] = useState<Store | null>(null)
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [restoring, setRestoring] = useState(false)
  const load = useCallback((first = false) => api<Store>('/admin/storage').then((r) => { setS(r); if (first) setUrl(r.url) }), [])
  useEffect(() => { load(true).catch((e) => toast(e.message, true)) }, [load, toast])
  useEffect(() => { const t = setInterval(() => { if (!document.hidden) load().catch(() => {}) }, 5000); return () => clearInterval(t) }, [load])
  if (!s) return <Spinner />
  const copy = (text: string, done: string) => navigator.clipboard.writeText(text).then(() => toast(done), () => toast('Copying is blocked here. Open Showhow over HTTPS and try again.', true))
  const save = async (change: Partial<Pick<Store, 'enabled' | 'offload'>>, done: string) => {
    setBusy(true)
    try { const r = await api<Store>('/admin/storage', { method: 'PUT', json: { enabled: s.enabled, offload: s.offload, url, ...change } }); setS(r); setUrl(r.url); toast(done) } catch (x) { toast((x as Error).message, true) }
    setBusy(false)
  }
  const parts = ([['Videos', s.usage.videos], ['Screenshots', s.usage.pictures], ['Exports', s.usage.exports], ['Desktop apps', s.usage.apps]] as const).map(([name, n]) => ({ name, n }))
  const other = Math.max(0, s.total - s.free - parts.reduce((a, p) => a + p.n, 0))
  const connected = !!s.url
  return (
    <>
      <div className="card stack">
        <h2>Storage</h2>
        <div>
          <p className="disk-line"><b>{size(s.free)} free</b> of {size(s.total)}</p>
          <div className="disk" role="img" aria-label={`${Math.round((1 - s.free / s.total) * 100)}% of the disk is in use`}>
            {parts.map((p, i) => p.n > 0 && <i key={p.name} className={`part-${i}`} style={{ flexGrow: p.n }} />)}
            <i className="part-other" style={{ flexGrow: other }} /><i className="part-free" style={{ flexGrow: s.free }} />
          </div>
          <ul className="disk-key">{parts.map((p, i) => <li key={p.name}><i className={`part-${i}`} />{p.name}<span>{size(p.n)}</span></li>)}<li><i className="part-other" />System and other<span>{size(other)}</span></li></ul>
        </div>
        {s.level !== 'fine' && <p className="warn" role="status">{s.level === 'critical' ? 'New recordings are paused until there is more room.' : 'Space is running low.'} {s.enabled ? 'Showhow is moving older videos to Google Drive.' : 'Connect Google Drive below, or delete guides you no longer need.'}</p>}
        <p className="muted">Showhow clears out leftovers by itself and tells admins before space runs out, at {size(s.low)} free. Turn on push or email under Notifications to get that on your phone too.</p>
      </div>
      <div className="card stack">
        <div className="row between"><h2>Copies in Google Drive</h2>{connected && s.enabled && <button type="button" className="btn small" disabled={!!s.doing} onClick={() => api<Store>('/admin/storage/run', { method: 'POST' }).then((r) => { setS(r); toast('Checking for changes') }).catch((e) => toast(e.message, true))}>Copy now</button>}</div>
        <p className="muted">A script in your Google account lets Showhow save a copy of every guide. It can only see files it made itself, nothing else in your Drive.</p>
        {connected && (
          <ul className="rows">
            <li><i className={s.trouble ? 'led bad' : s.enabled ? 'led good' : 'led'} /><span><b>{s.copied} of {s.guides} guide{s.guides === 1 ? '' : 's'} copied</b><small>{s.trouble || (!s.enabled ? 'New copies are turned off' : s.doing || (s.last ? `Up to date ${ago(s.last)}` : 'Starting soon'))}</small></span></li>
            {s.drive_space && <li><i className="led good" /><span><b>Google storage</b><small>{size(s.drive_space.used)} used{s.drive_space.total ? ` of ${size(s.drive_space.total)}` : ''}</small></span></li>}
            {s.away > 0 && <li><i className="led good" /><span><b>{s.away} guide{s.away === 1 ? ' plays' : 's play'} from Google Drive</b><small>Don't delete the Showhow backup folder. These videos are only there.</small></span></li>}
          </ul>
        )}
        <details open={!connected}>
          <summary>{connected ? 'Script and address' : 'Set it up'}</summary>
          <form className="stack setup-form" onSubmit={(e) => { e.preventDefault(); save({ enabled: true }, 'Google Drive is connected') }}>
            <ol className="setup">
              <li>Open <a href="https://script.google.com/create" target="_blank" rel="noreferrer">a new Apps Script project</a>. Keep it separate from the email script.</li>
              <li>Copy the script, replace everything in <b>Code.gs</b> with it, and save. It contains a private key, so don't share it.<div><button type="button" className="btn" onClick={() => copy(s.script, 'Script copied')}><Copy size={17} aria-hidden />Copy script</button></div></li>
              <li>Open <b>Project Settings</b> and tick <b>Show "appsscript.json" manifest file in editor</b>. Back in the editor, replace everything in <b>appsscript.json</b> with this, and save.<div><button type="button" className="btn" onClick={() => copy(s.manifest, 'appsscript.json copied')}><Copy size={17} aria-hidden />Copy appsscript.json</button></div></li>
              <li>Choose <b>Deploy</b>, <b>New deployment</b>, <b>Web app</b>. Set <b>Execute as</b> to <b>Me</b> and <b>Who has access</b> to <b>Anyone</b>, then approve access.</li>
              <li>Paste the web app URL below. Showhow checks that it works.</li>
            </ol>
            <label>Web app URL<input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://script.google.com/macros/s/.../exec" autoComplete="off" /></label>
            <div><button className="btn primary" disabled={busy || !url.trim()}>{busy ? 'Checking' : connected ? 'Save' : 'Connect'}</button></div>
          </form>
        </details>
        {connected && <>
          <Switch label="Copy guides to Google Drive" hint="New and changed guides within minutes, and the database once a day" checked={s.enabled} disabled={busy} onChange={(v) => save({ enabled: v }, 'Saved')} />
          <Switch label="Free up space by itself" hint="When the disk gets full, the videos you used least stay only in Google Drive. They still play." checked={s.offload} disabled={busy || !s.enabled} onChange={(v) => save({ offload: v }, 'Saved')} />
          <div className="row between"><span className="muted">Lost guides on this server?</span><button type="button" className="btn small" onClick={() => setRestoring(true)}>Bring back missing guides</button></div>
        </>}
      </div>
      {restoring && <Restore onClose={() => setRestoring(false)} />}
    </>
  )
}

function Restore({ onClose }: { onClose: () => void }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  return (
    <Dialog title="Bring back missing guides" onClose={onClose}>
      <p className="muted">Showhow looks for guides that are in Google Drive but not on this server, and adds them. Guides you have now don't change. You get a notification when it's done.</p>
      <footer>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="button" className="btn primary" disabled={busy} onClick={async () => { setBusy(true); try { await api('/admin/storage/restore', { method: 'POST' }); toast('Looking for missing guides'); onClose() } catch (x) { toast((x as Error).message, true); setBusy(false) } }}>Bring back</button>
      </footer>
    </Dialog>
  )
}

type Device = { id: number; kind: string; label: string; created: number; last_seen: number; current: boolean }
function Devices() {
  const toast = useToast()
  const [list, setList] = useState<Device[] | null>(null)
  const load = useCallback(() => { api<Device[]>('/me/sessions').then(setList).catch((e) => toast(e.message, true)) }, [toast])
  useEffect(load, [load])
  return (
    <>
      <div className="card row between"><div><h2>Desktop app</h2><p className="muted">For Windows and Mac. It notices clicks, so steps are more exact.</p></div><Link className="btn" to="/download"><MonitorDown size={17} aria-hidden />Get the app</Link></div>
      <div className="card stack">
        <h2>Signed in</h2>
        {!list ? <Spinner /> : <ul className="rows">{list.map((d) => (
          <li key={d.id}><Laptop size={20} aria-hidden /><span><b>{d.label}</b><small>{d.current ? 'This device' : `Last used ${ago(d.last_seen)}`}{d.kind === 'desktop' && ', desktop app'}</small></span>
            {!d.current && <button type="button" className="btn small" onClick={() => api(`/me/sessions/${d.id}`, { method: 'DELETE' }).then(load).catch((e) => toast(e.message, true))}>Sign out</button>}</li>
        ))}</ul>}
      </div>
    </>
  )
}

type Person = User & { recordings: number }
function People() {
  const me = useUser()
  const toast = useToast()
  const [list, setList] = useState<Person[] | null>(null)
  const [adding, setAdding] = useState(false)
  const load = useCallback(() => { api<Person[]>('/admin/users').then(setList).catch((e) => toast(e.message, true)) }, [toast])
  useEffect(load, [load])
  const patch = (id: number, json: object) => api(`/admin/users/${id}`, { method: 'PATCH', json }).then(load).catch((e) => toast(e.message, true))
  return (
    <div className="card stack">
      <div className="row between"><h2>People</h2><button type="button" className="btn" onClick={() => setAdding(true)}><UserPlus size={17} aria-hidden />Add person</button></div>
      <p className="muted">Guides stay private to whoever recorded them, including from admins.</p>
      {!list ? <Spinner /> : <ul className="rows">{list.map((p) => (
        <li key={p.id} className={p.disabled ? 'off' : ''}><span><b>{p.name}</b><small>{p.email}, {p.recordings} guide{p.recordings === 1 ? '' : 's'}{p.disabled && ', turned off'}</small></span>
          {p.id === me.id ? <small className="muted">You</small> : <>
            <select aria-label={`Role for ${p.name}`} value={p.role} onChange={(e) => patch(p.id, { role: e.target.value })}><option value="member">Member</option><option value="admin">Admin</option></select>
            <button type="button" className="btn small" onClick={() => patch(p.id, { disabled: !p.disabled })}>{p.disabled ? 'Turn on' : 'Turn off'}</button></>}</li>
      ))}</ul>}
      {adding && <Dialog title="Add a person" onClose={() => setAdding(false)}>
        <form className="stack" onSubmit={async (e) => { try { await api('/admin/users', { json: form(e) }); setAdding(false); load(); toast('Added') } catch (x) { toast((x as Error).message, true) } }}>
          <label>Name<input name="name" required maxLength={80} /></label>
          <label>Email<input name="email" type="email" required /></label>
          <label>Temporary password<input name="password" type="text" minLength={10} required autoComplete="off" /><small>Share it privately. They can change it in Settings.</small></label>
          <footer><button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn primary">Add person</button></footer>
        </form></Dialog>}
    </div>
  )
}

type Access = { allow_signup: boolean; password_login: boolean; enabled: boolean; name: string; issuer: string; client_id: string; has_secret: boolean; auto_create: boolean; allowed_domains: string; redirect_uris: string[] }
const PRESETS: Record<string, [string, string]> = {
  Authentik: ['https://auth.example.com/application/o/showhow', 'authentik'], Google: ['https://accounts.google.com', 'Google'],
  'Microsoft Entra': ['https://login.microsoftonline.com/TENANT-ID/v2.0', 'Microsoft'], Keycloak: ['https://keycloak.example.com/realms/REALM', 'Keycloak'], Okta: ['https://YOUR-ORG.okta.com', 'Okta'],
}
function SignIn() {
  const toast = useToast()
  const [a, setA] = useState<Access | null>(null)
  const [secret, setSecret] = useState('')
  useEffect(() => { api<Access>('/admin/access').then(setA).catch((e) => toast(e.message, true)) }, [toast])
  if (!a) return <Spinner />
  const set = (p: Partial<Access>) => setA({ ...a, ...p })
  return (
    <form className="stack" onSubmit={async (e) => {
      e.preventDefault()
      const { has_secret: _h, redirect_uris: _r, ...rest } = a
      try { setA(await api<Access>('/admin/access', { method: 'PUT', json: { ...rest, client_secret: secret || null } })); setSecret(''); toast('Saved') } catch (x) { toast((x as Error).message, true) }
    }}>
      <div className="card stack">
        <h2>Single sign-on</h2>
        <Switch label="Let people sign in with your identity provider" hint="Any OpenID Connect provider works" checked={a.enabled} onChange={(v) => set({ enabled: v })} />
        <div className="chips" role="group" aria-label="Fill in an example">{Object.entries(PRESETS).map(([n, [issuer, name]]) => <button key={n} type="button" onClick={() => set({ issuer, name })}>{n}</button>)}</div>
        <label>Button name<input value={a.name} onChange={(e) => set({ name: e.target.value })} maxLength={40} required /></label>
        <label>Issuer URL<input value={a.issuer} onChange={(e) => set({ issuer: e.target.value })} placeholder="https://" /></label>
        <label>Client ID<input value={a.client_id} onChange={(e) => set({ client_id: e.target.value })} autoComplete="off" /></label>
        <label>Client secret<input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} placeholder={a.has_secret ? 'Saved. Type to replace it.' : ''} autoComplete="new-password" /></label>
        <label>Allowed email domains<input value={a.allowed_domains} onChange={(e) => set({ allowed_domains: e.target.value })} placeholder="example.com, example.org" /><small>Leave blank to allow any domain your provider signs in</small></label>
        <Switch label="Create accounts on first sign-in" checked={a.auto_create} onChange={(v) => set({ auto_create: v })} />
        <div className="field-note"><b>Redirect URLs to add at your provider</b>{a.redirect_uris.map((u) => <code key={u}>{u}</code>)}</div>
      </div>
      <div className="card stack">
        <h2>Passwords</h2>
        <Switch label="Allow signing in with a password" checked={a.password_login} onChange={(v) => set({ password_login: v })} />
        <Switch label="Let anyone create an account" hint="Leave off if this server is on the internet" checked={a.allow_signup} onChange={(v) => set({ allow_signup: v })} />
      </div>
      <div><button className="btn primary">Save</button></div>
    </form>
  )
}

type Health = { ollama: boolean; vision: boolean; text: boolean; whisper: boolean | null; vision_model: string; text_model: string; disk_free: number; disk_total: number; queue: number }
type Problem = { id: number; app: 'desktop' | 'web' | 'server'; version: string; system: string; message: string; detail: string; count: number; last: number }
const PLACES = { desktop: 'Desktop app', web: 'Website', server: 'Server' }

function issueLink(p: Problem) {
  const body = `**Where:** ${PLACES[p.app]} ${p.version}\n**System:** ${p.system || 'Not known'}\n**Seen:** ${p.count} time${p.count === 1 ? '' : 's'}\n\n**What were you doing?**\n\n\n**Technical details**\n\`\`\`\n${p.detail.slice(0, 3500)}\n\`\`\``
  return `https://github.com/chartmann1590/showhow/issues/new?title=${encodeURIComponent(p.message)}&body=${encodeURIComponent(body)}`
}

function Problems() {
  const toast = useToast()
  const [list, setList] = useState<Problem[] | null>(null)
  useEffect(() => { api<Problem[]>('/admin/problems').then(setList).catch((e) => toast(e.message, true)) }, [toast])
  if (!list) return null
  return (
    <div className="card stack">
      <div className="row between"><h2>Problems</h2>{list.length > 0 && <button type="button" className="btn small" onClick={() => api('/admin/problems', { method: 'DELETE' }).then(() => setList([])).catch((e) => toast(e.message, true))}>Clear list</button>}</div>
      <p className="muted">{list.length ? 'Errors from the desktop app, the website and this server. They stay here unless you report one. GitHub issues are public, so read it over before you submit it.' : 'No errors. If the desktop app, the website or this server runs into one, it shows up here and admins are told.'}</p>
      {list.length > 0 && <ul className="rows">{list.map((p) => (
        <li key={p.id} className="problem"><i className="led bad" /><span><b>{p.message}</b><small>{PLACES[p.app]} {p.version}, {p.count > 1 ? `${p.count} times, last ` : ''}{ago(p.last)}</small>
          {p.detail && <details><summary>Details</summary><pre>{p.detail}</pre></details>}</span>
          <a className="btn small" href={issueLink(p)} target="_blank" rel="noreferrer">Report on GitHub</a></li>))}</ul>}
    </div>
  )
}

function System() {
  const [h, setH] = useState<Health | null>(null)
  const toast = useToast()
  useEffect(() => { api<Health>('/admin/health').then(setH).catch((e) => toast(e.message, true)) }, [toast])
  if (!h) return <Spinner />
  const row = (name: string, ok: boolean | null, detail: string) => <li><i className={ok === null ? 'led' : ok ? 'led good' : 'led bad'} /><span><b>{name}</b><small>{detail}</small></span><small>{ok === null ? 'Not set up' : ok ? 'Working' : 'Not available'}</small></li>
  return (
    <div className="card stack">
      <h2>System</h2>
      <ul className="rows">
        {row('AI server', h.ollama, 'Ollama')}
        {row('Vision model', h.vision, `${h.vision_model}, watches each step`)}
        {row('Writing model', h.text, `${h.text_model}, writes the guide`)}
        {row('Narration', h.whisper, 'whisper.cpp, turns speech into text')}
        {row('Storage', h.disk_free > 2 ** 30, `${(h.disk_free / 2 ** 30).toFixed(1)} GB free of ${(h.disk_total / 2 ** 30).toFixed(0)} GB`)}
      </ul>
      <p className="muted">{h.queue ? `${h.queue} recording${h.queue === 1 ? '' : 's'} being worked on` : 'No recordings waiting'}</p>
    </div>
  )
}
