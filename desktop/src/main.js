'use strict'
const { app, BrowserWindow, Tray, Menu, Notification, ipcMain, desktopCapturer, screen, session, shell, globalShortcut, safeStorage, systemPreferences, nativeImage, nativeTheme, net } = require('electron')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { randomUUID } = require('node:crypto')
const { Api, serverAddress } = require('./api')
const { InputLog } = require('./input')
const { insideWindow } = require('./windowrect')

const mac = process.platform === 'darwin'
const SHORTCUT = 'Alt+Shift+R'
if (process.env.SHOWHOW_PROFILE) app.setPath('userData', path.resolve(process.env.SHOWHOW_PROFILE))
if (!app.requestSingleInstanceLock()) app.quit()
app.setAppUserModelId('app.showhow.desktop')

const file = (...p) => path.join(app.getPath('userData'), ...p)
const asset = (n) => path.join(__dirname, '..', 'assets', n)
const ui = (n) => path.join(__dirname, 'ui', n)

// ------------------------------------------------------------------ settings
let config = { server: '', token: '', user: null, mic: false, launch: false, hint: true }
function loadConfig() {
  try {
    const raw = JSON.parse(fs.readFileSync(file('config.json'), 'utf8'))
    config = { ...config, ...raw, token: '' }
    if (raw.token && safeStorage.isEncryptionAvailable()) config.token = safeStorage.decryptString(Buffer.from(raw.token, 'base64'))
  } catch { /* first run, or the keychain entry is gone: sign in again */ }
}
function saveConfig() {
  const token = config.token && safeStorage.isEncryptionAvailable() ? safeStorage.encryptString(config.token).toString('base64') : ''
  fs.writeFileSync(file('config.json'), JSON.stringify({ ...config, token }), { mode: 0o600 })
}
const api = () => new Api((u, o) => net.fetch(u, o), config.server, config.token)

// --------------------------------------------------------------------- state
let win, tray, hud, frame, recorder, pairing = null, quitting = false
let jobs = []      // recordings on this computer that still need sending
let remote = []    // latest guides from the server
let live = null    // the recording in progress
const activeStatus = new Set(['queued', 'processing'])

const view = () => ({
  server: config.server, user: config.user, connected: !!config.token, pairing: pairing && { code: pairing.code, error: pairing.error },
  mic: config.mic, launch: config.launch, shortcut: mac ? '⌥⇧R' : 'Alt+Shift+R', recording: live ? { phase: live.phase, paused: !!live.pausedAt } : null,
  jobs: jobs.map((j) => ({ id: j.id, title: j.title, progress: j.progress || 0, error: j.error || '' })),
  guides: remote.slice(0, 12).map((g) => ({ id: g.id, title: g.title, status: g.status, progress: g.progress, steps: g.steps, created: g.created, duration: g.duration })),
})
function publish() {
  const v = view()
  for (const w of [win, hud]) if (w && !w.isDestroyed()) w.webContents.send('state', v)
  if (tray) tray.setContextMenu(trayMenu())
}

// ------------------------------------------------------------------- windows
const prefs = { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true, nodeIntegration: false }
const overlay = { frame: false, transparent: true, resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, hasShadow: false, show: false, enableLargerThanScreen: true, webPreferences: prefs }

function lock(w) {
  w.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  w.webContents.on('will-navigate', (e) => e.preventDefault())
}
const barColors = () => (nativeTheme.shouldUseDarkColors ? { color: '#0f131a', symbolColor: '#eef1f5' } : { color: '#ffffff', symbolColor: '#12171f' })

function showMain() {
  if (win && !win.isDestroyed()) { win.show(); win.focus(); return }
  win = new BrowserWindow({
    width: 460, height: 740, minWidth: 420, minHeight: 600, show: false, title: 'Showhow', icon: asset('tray@2x.png'),
    backgroundColor: barColors().color, titleBarStyle: mac ? 'hiddenInset' : 'hidden', ...(mac ? {} : { titleBarOverlay: { ...barColors(), height: 40 } }), webPreferences: prefs,
  })
  lock(win)
  win.setMenuBarVisibility(false)
  win.loadFile(ui('index.html'))
  win.once('ready-to-show', () => win.show())
  win.on('close', (e) => {
    if (quitting) return
    e.preventDefault()
    win.hide()
    if (config.hint) { config.hint = false; saveConfig(); notify('Showhow is still running', `Open it from the ${mac ? 'menu bar' : 'system tray'}, or press ${view().shortcut} to record.`) }
  })
}
nativeTheme.on('updated', () => { if (!mac && win && !win.isDestroyed()) win.setTitleBarOverlay({ ...barColors(), height: 40 }) })

function notify(title, body, url) {
  if (!Notification.isSupported()) return
  const n = new Notification({ title, body, icon: mac ? undefined : asset('tray@2x.png') })
  n.on('click', () => (url ? shell.openExternal(url) : showMain()))
  n.show()
}

function trayMenu() {
  const items = live
    ? [{ label: live.pausedAt ? 'Resume' : 'Pause', enabled: live.phase === 'live', click: togglePause }, { label: 'Finish recording', enabled: live.phase === 'live', click: finish }]
    : [{ label: 'Record the screen', enabled: !!config.token, accelerator: SHORTCUT, click: () => quickRecord() }]
  return Menu.buildFromTemplate([...items, { type: 'separator' }, { label: 'Open Showhow', click: showMain }, { label: 'Guides in the browser', enabled: !!config.server, click: () => shell.openExternal(config.server) }, { type: 'separator' }, { label: 'Quit', click: quit }])
}
function quit() {
  if (live) { notify('Still recording', 'Finish or discard the recording first.'); return }
  quitting = true
  app.quit()
}

// ------------------------------------------------------------------- pairing
async function connect(address) {
  const server = serverAddress(address)
  const a = new Api((u, o) => net.fetch(u, o), server, '')
  await a.call('/health')
  const p = await a.call('/device/start', { json: { label: `${os.hostname().replace(/\.local$/, '')} (${mac ? 'Mac' : process.platform === 'win32' ? 'Windows' : 'Linux'})`.slice(0, 100) } })
  const mine = pairing = { code: p.user_code, error: '' }
  publish()
  await shell.openExternal(server + p.path)
  const until = Date.now() + p.expires_in * 1000
  ;(async () => {
    while (pairing === mine && Date.now() < until) {
      await new Promise((r) => setTimeout(r, p.interval * 1000))
      if (pairing !== mine) return
      try {
        const r = await a.call('/device/token', { json: { device_code: p.device_code } })
        if (r.status !== 'approved') continue
        Object.assign(config, { server, token: r.token, user: { name: r.user.name, email: r.user.email } })
        pairing = null
        saveConfig(); showMain(); refresh(); sendAll(); publish()
        return
      } catch (e) { if (e.status) { mine.error = e.message; publish(); return } }
    }
    if (pairing === mine) { mine.error = 'The code expired. Try again.'; publish() }
  })()
}
async function disconnect() {
  await api().call('/auth/logout', { method: 'POST' }).catch(() => {})
  Object.assign(config, { token: '', user: null })
  remote = []
  saveConfig(); publish()
}

// ------------------------------------------------------------- guide statuses
let timer = null
async function refresh() {
  clearTimeout(timer)
  if (config.token) {
    try {
      const next = await api().call('/recordings')
      for (const g of next) {
        const old = remote.find((r) => r.id === g.id)
        if (old && activeStatus.has(old.status) && g.status === 'ready') notify('Your guide is ready', `${g.title}, ${g.steps} step${g.steps === 1 ? '' : 's'}`, `${config.server}/r/${g.id}`)
        if (old && activeStatus.has(old.status) && g.status === 'failed') notify('Your guide needs attention', g.title, `${config.server}/r/${g.id}`)
      }
      remote = next
    } catch (e) { if (e.status === 401) { Object.assign(config, { token: '', user: null }); remote = []; saveConfig() } }
    publish()
  }
  timer = setTimeout(refresh, remote.some((g) => activeStatus.has(g.status)) ? 4000 : 60000)
}

// ----------------------------------------------------------------- recording
async function sources() {
  const list = await desktopCapturer.getSources({ types: ['screen', 'window'], thumbnailSize: { width: 480, height: 300 }, fetchWindowIcons: true })
  const own = new Set(BrowserWindow.getAllWindows().map((w) => w.getMediaSourceId().split(':')[1]))
  const displays = screen.getAllDisplays()
  return list.filter((s) => s.id.startsWith('screen') || (!own.has(s.id.split(':')[1]) && !s.thumbnail.isEmpty())).map((s, i) => {
    const d = displays.find((x) => String(x.id) === s.display_id) || (s.id.startsWith('screen') ? displays[i] : null)
    return { id: s.id, kind: s.id.startsWith('screen') ? 'screen' : 'window', name: s.id.startsWith('screen') ? (displays.length > 1 ? `Screen ${i + 1}` : 'Entire screen') : s.name, display: d ? d.id : null, thumb: s.thumbnail.toDataURL(), icon: s.appIcon && !s.appIcon.isEmpty() ? s.appIcon.toDataURL() : null }
  })
}

let areaResolve = null
/** Dim every display and let the person drag out a rectangle. */
async function pickArea() {
  win?.hide()
  const wins = screen.getAllDisplays().map((d) => {
    const w = new BrowserWindow({ ...overlay, ...d.bounds, focusable: true })
    w.setAlwaysOnTop(true, 'screen-saver')
    if (mac) w.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
    lock(w)
    w.loadFile(ui('area.html'))
    w.webContents.once('did-finish-load', () => { w.setBounds(d.bounds); w.show(); w.focus(); w.webContents.send('area', { display: d.id }) })
    return w
  })
  const picked = await new Promise((r) => { areaResolve = r })
  areaResolve = null
  wins.forEach((w) => w.destroy())
  if (!picked) { showMain(); return null }
  const d = screen.getAllDisplays().find((x) => x.id === picked.display)
  return { display: d.id, x: picked.x / d.bounds.width, y: picked.y / d.bounds.height, w: picked.w / d.bounds.width, h: picked.h / d.bounds.height }
}

function permissions() {
  if (!mac) return { screen: true, input: true, mic: true }
  return { screen: systemPreferences.getMediaAccessStatus('screen') === 'granted', input: systemPreferences.isTrustedAccessibilityClient(false), mic: systemPreferences.getMediaAccessStatus('microphone') !== 'denied' }
}

let hook = null
function inputHook() {
  if (hook || !permissions().input) return hook
  try {
    hook = require('uiohook-napi').uIOhook
    hook.on('mousedown', (e) => live?.log.mouse(e))
    hook.on('keydown', (e) => live?.log.key(e))
  } catch (e) { console.error('input tracking is off:', e.message) }
  return hook
}

const elapsed = () => (!live?.startedAt ? 0 : (live.pausedAt || Date.now()) - live.startedAt - live.banked)

/** Turn a global pointer position into 0..1 inside the recorded picture. */
function locate(x, y) {
  const inHud = (p) => { const b = hud && !hud.isDestroyed() && hud.getBounds(); return b && p.x >= b.x && p.x <= b.x + b.width && p.y >= b.y && p.y <= b.y + b.height }
  const p = process.platform === 'win32' ? screen.screenToDipPoint({ x, y }) : { x, y }
  if (inHud(p)) return null
  if (live.source.kind === 'window') return insideWindow(live.source.id, x, y)
  const d = screen.getAllDisplays().find((q) => q.id === live.display)
  if (!d) return null
  let px = (p.x - d.bounds.x) / d.bounds.width, py = (p.y - d.bounds.y) / d.bounds.height
  if (live.area) { px = (px - live.area.x) / live.area.w; py = (py - live.area.y) / live.area.h }
  return px >= 0 && px <= 1 && py >= 0 && py <= 1 ? { x: px, y: py } : null
}

async function record({ sourceId, area, title, mic }) {
  if (live) return
  if (!config.token) throw new Error('Connect to your server first.')
  const all = await desktopCapturer.getSources({ types: ['screen', 'window'], thumbnailSize: { width: 1, height: 1 } })
  const displays = screen.getAllDisplays()
  const screens = all.filter((s) => s.id.startsWith('screen'))
  const source = area ? screens.find((s) => s.display_id === String(area.display)) || screens[Math.max(0, displays.findIndex((d) => d.id === area.display))] : all.find((s) => s.id === sourceId)
  if (!source) throw new Error('That window or screen is no longer available.')
  if (mic && mac && !(await systemPreferences.askForMediaAccess('microphone'))) throw new Error('Microphone access is off. Allow it in System Settings, or turn narration off.')
  const kind = source.id.startsWith('screen') ? 'screen' : 'window'
  const display = area ? area.display : Number(source.display_id) || displays[Math.max(0, screens.indexOf(source))]?.id || screen.getPrimaryDisplay().id
  const id = randomUUID()
  fs.mkdirSync(file('recordings'), { recursive: true })
  live = { id, title: String(title || '').trim().slice(0, 120), source: { id: source.id, kind, capture: source }, area: area || null, display, mic: !!mic, phase: 'count', startedAt: 0, banked: 0, pausedAt: 0, out: fs.createWriteStream(file('recordings', `${id}.webm`)) }
  live.log = new InputLog({ mac, locate, now: () => (live?.phase === 'live' && !live.pausedAt ? elapsed() : null) })
  config.mic = !!mic
  saveConfig()
  win?.hide()
  const d = displays.find((q) => q.id === display) || screen.getPrimaryDisplay()
  if (area) showFrame(d, area)
  await showHud(d)
  publish()
  const mine = live
  for (let n = 3; n > 0; n--) {
    hud.webContents.send('count', n)
    await new Promise((r) => setTimeout(r, 1000))
    if (live !== mine) return
  }
  recorder = new BrowserWindow({ show: false, webPreferences: { ...prefs, backgroundThrottling: false } })
  lock(recorder)
  await recorder.loadFile(ui('recorder.html'))
  if (live !== mine) return
  recorder.webContents.send('rec-start', { mic: live.mic, area: live.area })
}

async function quickRecord() {
  if (live) { if (live.phase === 'live') finish(); return }
  if (!config.token) { showMain(); return }
  const near = screen.getDisplayNearestPoint(screen.getCursorScreenPoint())
  const s = (await sources()).filter((x) => x.kind === 'screen')
  await record({ sourceId: (s.find((x) => x.display === near.id) || s[0])?.id, title: '', mic: config.mic }).catch((e) => { showMain(); notify("Couldn't start recording", e.message) })
}

async function showHud(d) {
  const w = 348, h = 76
  hud = new BrowserWindow({ ...overlay, movable: true, focusable: !mac, width: w, height: h, x: Math.round(d.workArea.x + (d.workArea.width - w) / 2), y: d.workArea.y + d.workArea.height - h - 24 })
  hud.setAlwaysOnTop(true, 'screen-saver')
  hud.setContentProtection(true) // keeps the controls out of the recording
  if (mac) hud.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
  lock(hud)
  await hud.loadFile(ui('hud.html'))
  hud.showInactive()
}
function showFrame(d, a) {
  const pad = 4, b = d.bounds
  frame = new BrowserWindow({ ...overlay, focusable: false, x: Math.round(b.x + a.x * b.width) - pad, y: Math.round(b.y + a.y * b.height) - pad, width: Math.round(a.w * b.width) + pad * 2, height: Math.round(a.h * b.height) + pad * 2 })
  frame.setIgnoreMouseEvents(true)
  frame.setAlwaysOnTop(true, 'screen-saver')
  frame.setContentProtection(true)
  frame.loadFile(ui('frame.html'))
  frame.once('ready-to-show', () => frame && !frame.isDestroyed() && frame.showInactive())
}

let ticker = null
ipcMain.on('rec-started', () => {
  if (!live) return
  live.startedAt = Date.now()
  live.phase = 'live'
  try { inputHook()?.start() } catch (e) { console.error('input tracking failed to start:', e.message) }
  ticker = setInterval(() => hud && !hud.isDestroyed() && hud.webContents.send('tick', elapsed() / 1000), 250)
  publish()
})
ipcMain.on('rec-chunk', (_e, b) => live?.out.write(Buffer.from(b)))
ipcMain.on('rec-failed', (_e, message) => { if (!live) return; teardown(true); showMain(); notify('Recording stopped', message) })

function togglePause() {
  if (live?.phase !== 'live') return
  if (live.pausedAt) { live.banked += Date.now() - live.pausedAt; live.pausedAt = 0 } else { live.pausedAt = Date.now(); live.log.endTyping() }
  recorder.webContents.send('rec-pause', !!live.pausedAt)
  publish()
}
function teardown(drop) {
  clearInterval(ticker)
  try { hook?.stop() } catch { /* already stopped */ }
  for (const w of [hud, frame, recorder]) if (w && !w.isDestroyed()) w.destroy()
  hud = frame = recorder = null
  const l = live
  live = null
  if (l && drop) l.out.end(() => fs.rm(file('recordings', `${l.id}.webm`), { force: true }, () => {}))
  publish()
  return l
}
function finish() {
  if (live?.phase !== 'live') return
  live.length = elapsed() / 1000
  live.phase = 'saving'
  publish()
  recorder.webContents.send('rec-stop')
}
ipcMain.on('rec-stopped', () => {
  if (!live) return
  live.length ??= elapsed() / 1000 // the shared window was closed
  const l = teardown(false)
  l.out.end(() => {
    const job = { id: l.id, title: l.title, duration: l.length, events: l.log.events, created: Date.now(), server: config.server }
    fs.writeFileSync(file('recordings', `${l.id}.json`), JSON.stringify(job))
    jobs.push(job)
    showMain(); publish(); sendAll()
  })
})

// ------------------------------------------------------------------- sending
function loadJobs() {
  const dir = file('recordings')
  if (!fs.existsSync(dir)) return
  for (const n of fs.readdirSync(dir)) {
    if (!n.endsWith('.json')) continue
    try { const j = JSON.parse(fs.readFileSync(path.join(dir, n), 'utf8')); if (fs.existsSync(path.join(dir, `${j.id}.webm`))) jobs.push(j) } catch { /* half-written file */ }
  }
}
const saveJob = (j) => fs.writeFileSync(file('recordings', `${j.id}.json`), JSON.stringify({ ...j, progress: undefined, error: undefined }))
function dropJob(j) {
  jobs = jobs.filter((x) => x !== j)
  for (const ext of ['webm', 'json']) fs.rm(file('recordings', `${j.id}.${ext}`), { force: true }, () => {})
}

let sending = false
async function sendAll() {
  if (sending || !config.token) return
  sending = true
  for (const j of [...jobs]) {
    if (!config.token || !jobs.includes(j) || j.server !== config.server) continue
    j.error = ''
    try {
      if (!j.remote) { j.remote = (await api().call('/recordings', { json: { title: j.title, source: 'desktop' } })).id; saveJob(j) }
      await api().upload(j.remote, file('recordings', `${j.id}.webm`), (p) => { j.progress = p; publish() })
      await api().call(`/recordings/${j.remote}/finish`, { json: { events: j.events, duration: j.duration } })
      dropJob(j)
      await refresh()
    } catch (e) {
      if (e.status === 404) { j.remote = null; saveJob(j) } // the server cleaned up a stale upload
      j.error = e.message
    }
    publish()
  }
  sending = false
}
setInterval(() => { if (jobs.length) sendAll() }, 60000)

// ----------------------------------------------------------------------- ipc
const reply = (fn) => async (_e, ...a) => { try { return { ok: await fn(...a) } } catch (e) { return { error: e.message } } }
const on = (name, fn) => ipcMain.handle(name, reply(fn))
on('state', view)
on('connect', connect)
on('cancelConnect', () => { pairing = null; publish() })
on('disconnect', disconnect)
on('sources', sources)
on('pickArea', pickArea)
on('areaDone', (r) => areaResolve?.(r))
on('record', record)
on('pause', togglePause)
on('finish', finish)
on('discard', () => { teardown(true); showMain() })
on('retry', sendAll)
on('forget', (id) => { const j = jobs.find((x) => x.id === id); if (j) dropJob(j); publish() })
on('open', (id) => shell.openExternal(/^[0-9a-f]{16}$/.test(id || '') ? `${config.server}/r/${id}` : config.server))
on('permissions', permissions)
on('openPermission', async (k) => {
  if (!mac) return
  if (k === 'input') systemPreferences.isTrustedAccessibilityClient(true)
  else if (k === 'screen') await desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 1, height: 1 } }).catch(() => {})
  await shell.openExternal(`x-apple.systempreferences:com.apple.preference.security?Privacy_${k === 'input' ? 'Accessibility' : 'ScreenCapture'}`)
})
on('settings', (s) => {
  if (typeof s.launch === 'boolean') { config.launch = s.launch; app.setLoginItemSettings({ openAtLogin: s.launch, args: ['--hidden'] }) }
  if (typeof s.mic === 'boolean') config.mic = s.mic
  saveConfig(); publish()
})

// ------------------------------------------------------------------- startup
app.on('second-instance', showMain)
app.on('activate', showMain)
app.on('window-all-closed', () => {})
app.on('before-quit', () => { quitting = true })
app.on('will-quit', () => globalShortcut.unregisterAll())
app.whenReady().then(() => {
  loadConfig(); loadJobs()
  if (mac) Menu.setApplicationMenu(Menu.buildFromTemplate([{ role: 'appMenu' }, { role: 'editMenu' }, { role: 'windowMenu' }]))
  // Only our own hidden recorder may capture, and only the source that was picked.
  session.defaultSession.setPermissionRequestHandler((wc, p, done) => done(!!recorder && wc === recorder.webContents && ['media', 'display-capture'].includes(p)))
  session.defaultSession.setDisplayMediaRequestHandler((_r, done) => (live ? done({ video: live.source.capture }) : done({})))
  tray = new Tray(mac ? nativeImage.createFromPath(asset('trayTemplate.png')) : asset('tray.png'))
  tray.setToolTip('Showhow')
  tray.setContextMenu(trayMenu())
  if (!mac) tray.on('click', showMain)
  globalShortcut.register(SHORTCUT, quickRecord)
  if (!process.argv.includes('--hidden')) showMain()
  refresh(); sendAll()
  if (process.env.SHOWHOW_TEST) require('../test/driver')({ windows: () => ({ win, hud, frame, recorder }), record, finish, pickArea, sources, view, connect, showMain })
})
