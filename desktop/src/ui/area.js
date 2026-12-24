'use strict'
const $ = (id) => document.getElementById(id)
let display = null, from = null, r = null
app.on('area', (d) => { display = d.display })
addEventListener('pointerdown', (e) => { if (e.button) return; from = { x: e.clientX, y: e.clientY }; document.body.setPointerCapture(e.pointerId); $('tip').hidden = true })
addEventListener('pointermove', (e) => {
  if (!from) return
  const x2 = Math.min(innerWidth, Math.max(0, e.clientX)), y2 = Math.min(innerHeight, Math.max(0, e.clientY))
  r = { x: Math.min(from.x, x2), y: Math.min(from.y, y2), w: Math.abs(x2 - from.x), h: Math.abs(y2 - from.y) }
  $('shade').classList.add('off'); $('box').hidden = false
  Object.assign($('box').style, { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` })
  $('size').textContent = `${Math.round(r.w)} × ${Math.round(r.h)}`; $('size').style.top = r.y < 40 ? '8px' : '-34px'
})
addEventListener('pointerup', () => {
  if (!from) return
  from = null
  if (r && r.w >= 80 && r.h >= 60) app.areaDone({ display, ...r })
  else { r = null; $('box').hidden = true; $('shade').classList.remove('off'); $('tip').hidden = false; $('tip').firstChild.textContent = 'Drag a larger area' }
})
addEventListener('keydown', (e) => { if (e.key === 'Escape') app.areaDone(null) })
