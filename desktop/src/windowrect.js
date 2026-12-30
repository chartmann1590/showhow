'use strict'
// Windows only: where a captured window is on screen right now, so clicks can be matched to the picture,
// keeping the recording controls in front, and noticing that someone looks at this computer from another one.
let api = null, user = null, programs = null
if (process.platform === 'win32') {
  try {
    const koffi = require('koffi')
    const RECT = koffi.struct('RECT', { left: 'long', top: 'long', right: 'long', bottom: 'long' })
    const frame = koffi.load('dwmapi.dll').func('long __stdcall DwmGetWindowAttribute(intptr_t hwnd, uint32_t attr, _Out_ RECT *rect, uint32_t size)')
    api = (hwnd) => {
      const r = {}
      return frame(hwnd, 9 /* DWMWA_EXTENDED_FRAME_BOUNDS */, r, koffi.sizeof(RECT)) === 0 ? r : null
    }
    const u = koffi.load('user32.dll'), k = koffi.load('kernel32.dll')
    user = {
      place: u.func('bool __stdcall SetWindowPos(intptr_t hwnd, intptr_t after, int x, int y, int cx, int cy, uint32_t flags)'),
      next: u.func('intptr_t __stdcall GetWindow(intptr_t hwnd, uint32_t which)'),
      visible: u.func('bool __stdcall IsWindowVisible(intptr_t hwnd)'),
      style: u.func('long __stdcall GetWindowLongW(intptr_t hwnd, int index)'),
      metric: u.func('int __stdcall GetSystemMetrics(int index)'),
    }
    const list = k.func('intptr_t __stdcall CreateToolhelp32Snapshot(uint32_t flags, uint32_t pid)'), close = k.func('bool __stdcall CloseHandle(intptr_t h)')
    const first = k.func('bool __stdcall Process32FirstW(intptr_t h, void *e)'), next = k.func('bool __stdcall Process32NextW(intptr_t h, void *e)')
    const session = k.func('bool __stdcall ProcessIdToSessionId(uint32_t pid, _Out_ uint32_t *session)')
    programs = async () => {
      // PROCESSENTRY32W, read by hand because this runs during a recording: 568 bytes, the process id at 8, the name from 44.
      const found = [], e = Buffer.alloc(568)
      const h = await new Promise((done, no) => list.async(2, 0, (err, v) => (err ? no(err) : done(v)))) // can take 0.3 s, so not on the main thread
      if (Number(h) === -1) return found
      e.writeUInt32LE(568, 0)
      for (let more = first(h, e); more; more = next(h, e)) {
        const pid = e.readUInt32LE(8)
        found.push({ name: e.toString('utf16le', 44, 564).split('\0', 1)[0].toLowerCase(), session: () => { const s = [0]; return session(pid, s) ? s[0] : 0 } })
      }
      close(h)
      return found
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

// These run only while someone is connected. MeshAgent always runs as a service, and in a person's session only when connected.
const VIEWERS = ['remoting_desktop.exe', 'remote_assistance_host.exe', 'teamviewer_desktop.exe', 'quickassist.exe']

/** Is someone looking at this computer from another one? They see a capture of the screen, without anything that hides from captures. */
async function viewedRemotely() {
  try { return !!user && (user.metric(0x1000 /* SM_REMOTESESSION */) !== 0 || (await programs()).some((p) => VIEWERS.includes(p.name) || (p.name === 'meshagent.exe' && p.session() > 0))) } catch { return false }
}

module.exports = { insideWindow, bringInFront, viewedRemotely }
