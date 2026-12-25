'use strict'
// Windows only: where a captured window is on screen right now, so clicks can be matched to the picture,
// and keeping the recording controls in front.
let api = null, user = null
if (process.platform === 'win32') {
  try {
    const koffi = require('koffi')
    const RECT = koffi.struct('RECT', { left: 'long', top: 'long', right: 'long', bottom: 'long' })
    const frame = koffi.load('dwmapi.dll').func('long __stdcall DwmGetWindowAttribute(intptr_t hwnd, uint32_t attr, _Out_ RECT *rect, uint32_t size)')
    api = (hwnd) => {
      const r = {}
      return frame(hwnd, 9 /* DWMWA_EXTENDED_FRAME_BOUNDS */, r, koffi.sizeof(RECT)) === 0 ? r : null
    }
    const u = koffi.load('user32.dll')
    user = {
      place: u.func('bool __stdcall SetWindowPos(intptr_t hwnd, intptr_t after, int x, int y, int cx, int cy, uint32_t flags)'),
      next: u.func('intptr_t __stdcall GetWindow(intptr_t hwnd, uint32_t which)'),
      visible: u.func('bool __stdcall IsWindowVisible(intptr_t hwnd)'),
      style: u.func('long __stdcall GetWindowLongW(intptr_t hwnd, int index)'),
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

/**
 * Keep an "always on top" window in front, without taking the focus. Windows can leave one marked as on top while a
 * maximized app covers it, and asking for the same mark again changes nothing. Taking the mark off first does.
 * Returns whether it had slipped behind.
 */
function bringInFront(w) {
  if (!user) { w.moveTop(); return false }
  const h = w.getNativeWindowHandle(), hwnd = h.length === 8 ? Number(h.readBigInt64LE()) : h.readInt32LE()
  let behind = !(user.style(hwnd, -20) & 8)
  // An ordinary window above one that is always on top means that Windows lost the order.
  for (let at = user.next(hwnd, 3), n = 0; at && n < 1000 && !behind; at = user.next(at, 3), n++) behind = user.visible(at) && !(user.style(at, -20) & 8)
  if (behind) {
    const keep = 0x0001 | 0x0002 | 0x0010 | 0x0200 // size, position, focus, owner
    user.place(hwnd, -2, 0, 0, 0, 0, keep)
    user.place(hwnd, -1, 0, 0, 0, 0, keep)
  }
  return behind
}

module.exports = { insideWindow, bringInFront }
