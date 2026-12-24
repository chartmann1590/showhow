'use strict'
const $ = (id) => document.getElementById(id)
const ICON = { pause: 'M8 5v14M16 5v14', play: 'M7 4.500v15l12-7.500z' }
let rec = { phase: 'count' }, asking = false
function draw() {
  const live = rec.phase === 'live' && !asking, saving = rec.phase === 'saving'
  $('hud').classList.toggle('paused', !!rec.paused)
  $('sure').hidden = !asking
  for (const id of ['dot', 'time', 'pause', 'finish']) $(id).hidden = !live
  $('discard').hidden = asking || saving
  $('count').hidden = rec.phase !== 'count'
  $('msg').hidden = !(rec.phase === 'count' || saving)
  $('msg').textContent = saving ? 'Saving your recording' : 'Get ready'
  $('pause').innerHTML = `<svg viewBox="0 0 24 24" width="20" height="20" fill="${rec.paused ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2.600" stroke-linecap="round" stroke-linejoin="round"><path d="${rec.paused ? ICON.play : ICON.pause}"/></svg>`
  $('pause').ariaLabel = rec.paused ? 'Resume' : 'Pause'
}
app.on('state', (s) => { if (s.recording) { rec = s.recording; draw() } })
app.on('count', (n) => { $('count').textContent = n })
app.on('tick', (t) => { const s = Math.floor(t), m = Math.floor(s / 60); $('time').textContent = m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}` })
$('pause').onclick = () => app.pause()
$('finish').onclick = () => app.finish()
$('discard').onclick = () => { if (rec.phase === 'count') app.discard(); else { asking = true; if (!rec.paused) app.pause(); draw() } }
$('no').onclick = () => { asking = false; if (rec.paused) app.pause(); draw() }
$('yes').onclick = () => app.discard()
draw()
