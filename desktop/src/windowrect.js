'use strict'
// Where a captured window is on screen right now (Windows only), so clicks can be matched to the picture.
let api = null
if (process.platform === 'win32') {
  try {
    const koffi = require('koffi')
    const RECT = koffi.struct('RECT', { left: 'long', top: 'long', right: 'long', bottom: 'long' })
    const frame = koffi.load('dwmapi.dll').func('long __stdcall DwmGetWindowAttribute(intptr_t hwnd, uint32_t attr, _Out_ RECT *rect, uint32_t size)')
    api = (hwnd) => {
      const r = {}
      return frame(hwnd, 9 /* DWMWA_EXTENDED_FRAME_BOUNDS */, r, koffi.sizeof(RECT)) === 0 ? r : null
    }
  } catch (e) { console.error('window tracking is off:', e.message) }
}

/** Physical-pixel point to a 0..1 position inside the window, or null when outside or unknown. */
function insideWindow(sourceId, x, y) {
  const hwnd = Number(/^window:(\d+):/.exec(sourceId)?.[1])
  const r = api && hwnd ? api(hwnd) : null
  if (!r || r.right <= r.left || r.bottom <= r.top) return null
  const px = (x - r.left) / (r.right - r.left), py = (y - r.top) / (r.bottom - r.top)
  return px >= 0 && px <= 1 && py >= 0 && py <= 1 ? { x: px, y: py } : null
}

module.exports = { insideWindow }
