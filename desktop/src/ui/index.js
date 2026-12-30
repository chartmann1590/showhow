'use strict'
const $ = (id) => document.getElementById(id)
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n }
const ask = async (p) => { const r = await p; if (r.error) throw new Error(r.error); return r.ok }
const show = (node, text) => { node.textContent = text || ''; node.hidden = !text }

let state = null, kind = 'screen', list = [], picked = null, area = null
document.body.classList.toggle('mac', app.mac)

function render(s) {
  const wasConnected = state?.connected
  state = s
  $('about-version').textContent = `Version ${s.version}`
  aboutUpdate()
  $('connect').hidden = s.connected
  $('home').hidden = !s.connected
  $('connect-form').hidden = !!s.pairing
  $('pairing').hidden = !s.pairing
  if (s.pairing) { $('code').textContent = s.pairing.code; show($('pair-err'), s.pairing.error) }
  if (!s.connected) { if (!$('server').value) $('server').value = s.server.replace(/^https:\/\//, ''); return }
  if (!wasConnected) { $('mic').checked = s.mic; load() }
  $('keys').textContent = s.shortcut
  $('who').textContent = s.user?.name || ''
  $('server-name').textContent = `Connected to ${s.server.replace(/^https?:\/\//, '')} as ${s.user?.email || ''}`
  $('launch').checked = s.launch
  $('reports').checked = s.reports
  $('remote').checked = s.remote
  $('update').hidden = !s.update; $('update').textContent = `Get the new version ${s.update}`
  const r = s.recording
  $('now').hidden = !r; $('setup').hidden = !!r
  if (r) {
    const live = r.phase === 'live'
    $('now').classList.toggle('paused', r.paused)
    $('now-what').textContent = live ? (r.paused ? 'Paused' : 'Recording') : r.phase === 'saving' ? 'Saving your recording' : 'Starting'
    $('now-time').textContent = clock(r.seconds)
    $('now-pause').textContent = r.paused ? 'Resume' : 'Pause'
    for (const id of ['now-pause', 'now-finish', 'now-discard']) $(id).disabled = !live
  } else sure(false)
  $('list').replaceChildren(...s.jobs.map(job), ...s.guides.map(guide), ...(s.jobs.length + s.guides.length ? [] : [el('li', { className: 'none', textContent: 'Your guides will show up here.' })]))
}
const clock = (t) => { const s = Math.floor(t), m = Math.floor(s / 60), two = (n) => String(n).padStart(2, '0'); return m >= 60 ? `${Math.floor(m / 60)}:${two(m % 60)}:${two(s % 60)}` : `${m}:${two(s % 60)}` }
function sure(on) { $('now-sure').hidden = !on; $('now-finish').parentNode.hidden = on }
function held(j) {
  const li = el('li', { className: 'held' }, el('b', { textContent: j.title || 'Unfinished recording' }), el('small', { textContent: `Showhow closed before it was finished, ${new Date(j.created).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}` }))
  li.append(el('div', { className: 'row' }, el('button', { className: 'btn', textContent: 'Delete', onclick: () => app.forget(j.id) }), el('button', { className: 'btn primary', textContent: 'Make the guide', onclick: () => app.retry(j.id) })))
  return li
}
function job(j) {
  if (j.held) return held(j)
  const b = el('button', { onclick: () => app.retry() }, el('b', { textContent: j.title || 'New recording' }), el('small', { textContent: j.error ? 'Try again' : `Uploading ${Math.round(j.progress * 100)}%` }))
  b.append(j.error ? el('small', { className: 'bad', textContent: `${j.error} It's saved on this computer.` }) : Object.assign(el('progress', { max: 1, value: j.progress }), { ariaLabel: 'Upload progress' }))
  return el('li', {}, b)
}
function guide(g) {
  const busy = g.status === 'queued' || g.status === 'processing'
  const b = el('button', { onclick: () => app.open(g.id) }, el('b', { textContent: g.title }), el('small', { className: g.status === 'failed' ? 'bad' : '', textContent: busy ? 'Writing' : g.status === 'failed' ? 'Needs attention' : `${g.steps} step${g.steps === 1 ? '' : 's'}` }))
  if (busy) b.append(Object.assign(el('progress', { max: 1, value: g.progress }), { ariaLabel: 'Progress' }))
  return el('li', {}, b)
}

async function load() {
  await perms()
  try { list = await ask(app.sources()) } catch { list = [] }
  if (!list.some((s) => s.id === picked)) picked = null
  draw()
}
function draw() {
  document.querySelectorAll('[data-kind]').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.kind === kind)))
  const box = $('picker'), items = list.filter((s) => s.kind === kind)
  box.classList.toggle('one', items.length === 1)
  if (kind === 'area') {
    box.replaceChildren(el('div', { className: area ? 'areabox set' : 'areabox' }, el('b', { textContent: area ? 'Area chosen' : 'Record part of a screen' }), el('span', { textContent: 'Only what is inside the frame leaves this computer.' }), el('button', { className: 'btn', textContent: area ? 'Choose again' : 'Choose an area', onclick: chooseArea })))
  } else {
    if (!items.some((s) => s.id === picked)) picked = items[0]?.id ?? null
    box.replaceChildren(...items.map((s) => {
      const pic = el('div', { className: 'pic' })
      pic.style.backgroundImage = `url("${s.thumb}")`
      const b = el('button', { className: 'src', title: s.name, onclick: () => { picked = s.id; draw() }, ondblclick: start }, pic, el('span', {}, ...(s.icon ? [el('img', { src: s.icon, alt: '' })] : []), el('b', { textContent: s.name })))
      b.setAttribute('role', 'option'); b.setAttribute('aria-selected', String(s.id === picked))
      return b
    }))
    if (!items.length) box.replaceChildren(el('div', { className: 'areabox' }, el('b', { textContent: kind === 'window' ? 'No open windows' : 'No screens found' }), el('span', { textContent: app.mac ? 'Showhow may need the Screen Recording permission.' : 'Open the app you want to record, then come back.' }), el('button', { className: 'btn', textContent: 'Look again', onclick: load })))
  }
  $('go').disabled = kind !== 'area' && !picked
}
async function chooseArea() { const r = await ask(app.pickArea()).catch(() => null); if (r) { area = r; draw(); start() } }

async function start() {
  if (kind === 'area' && !area) return chooseArea()
  show($('err'), '')
  $('go').disabled = true
  try { await ask(app.record({ sourceId: picked, area: kind === 'area' ? area : null, title: $('title').value, mic: $('mic').checked })); $('title').value = '' } catch (e) { show($('err'), e.message) }
  $('go').disabled = false
}

async function perms() {
  const p = await ask(app.permissions()).catch(() => ({ screen: true, input: true })), box = $('perm'), rows = []
  const row = (text, key) => el('div', {}, el('span', { textContent: text }), el('button', { className: 'btn', textContent: 'Allow', onclick: () => app.openPermission(key) }))
  if (!p.screen) rows.push(row('Let Showhow record the screen', 'screen'))
  if (!p.input) rows.push(row('Let Showhow see clicks, for exact steps', 'input'))
  box.replaceChildren(...rows)
  box.hidden = !rows.length
}

document.querySelectorAll('[data-kind]').forEach((t) => { t.onclick = () => { kind = t.dataset.kind; load(); draw() } })
$('connect-form').onsubmit = async (e) => {
  e.preventDefault(); show($('connect-err'), ''); $('connect-go').disabled = true
  try { await ask(app.connect($('server').value)) } catch (x) { show($('connect-err'), x.message) }
  $('connect-go').disabled = false
}
$('pair-cancel').onclick = () => app.cancelConnect()
$('go').onclick = start
$('mic').onchange = (e) => app.settings({ mic: e.target.checked })
$('launch').onchange = (e) => app.settings({ launch: e.target.checked })
$('remote').onchange = (e) => app.settings({ remote: e.target.checked })
$('reports').onchange = (e) => app.settings({ reports: e.target.checked })

// About and updates
let checking = '', latest = false
function aboutUpdate() {
  $('about-check').disabled = checking === 'busy'
  $('about-check').textContent = state.update ? `Get version ${state.update}` : 'Check for updates'
  $('about-state').textContent = checking === 'busy' ? 'Checking for updates' : state.update ? `Version ${state.update} is ready to download.` : checking || (latest ? 'You have the latest version.' : 'Updates come from your Showhow server.')
}
async function check() {
  checking = 'busy'; aboutUpdate()
  try { await ask(app.checkUpdate()); latest = true; checking = '' } catch (e) { checking = e.message }
  aboutUpdate()
}
function about() { $('prefs').close(); if (!$('about').open) $('about').showModal(); if (!state?.update) check() }
app.on('about', about)
$('about-btn').onclick = about
$('about-link').onclick = about
$('about-check').onclick = () => (state.update ? app.update() : check())
$('about-close').onclick = () => $('about').close()
for (const k of ['news', 'issue', 'log']) $(`about-${k}`).onclick = () => app.link(k)
$('update').onclick = () => app.update()
$('now-finish').onclick = () => app.finish()
$('now-pause').onclick = () => app.pause()
$('now-discard').onclick = () => sure(true)
$('now-keep').onclick = () => sure(false)
$('now-drop').onclick = () => app.discard()
app.on('tick', (t) => { $('now-time').textContent = clock(t) })
$('all').onclick = () => app.open()
$('prefs-btn').onclick = () => $('prefs').showModal()
$('prefs-close').onclick = () => $('prefs').close()
$('signout').onclick = () => { $('prefs').close(); app.disconnect() }
window.addEventListener('focus', () => { if (state?.connected) load() })
app.on('state', render)
ask(app.state()).then(render)
