'use strict'
// Notices clicks and when typing happens. It never keeps which characters were typed:
// only the time span, plus the names of shortcuts such as Ctrl+S.

const LETTERS = { 16: 'Q', 17: 'W', 18: 'E', 19: 'R', 20: 'T', 21: 'Y', 22: 'U', 23: 'I', 24: 'O', 25: 'P', 30: 'A', 31: 'S', 32: 'D', 33: 'F', 34: 'G', 35: 'H', 36: 'J', 37: 'K', 38: 'L', 44: 'Z', 45: 'X', 46: 'C', 47: 'V', 48: 'B', 49: 'N', 50: 'M' }
const MODIFIERS = new Set([29, 3613, 42, 54, 56, 3640, 3675, 3676, 58])
const ENTER = new Set([28, 3612])
const BUTTONS = { 1: 'left', 2: 'right', 3: 'middle' }
const GAP = 1500

class InputLog {
  /** @param {{now: () => number|null, locate: (x: number, y: number) => {x: number, y: number}|null, mac: boolean}} o */
  constructor(o) {
    Object.assign(this, o)
    this.events = []
    this.span = null
    this.lastKey = 0
  }

  mouse(e) {
    const t = this.now()
    if (t === null) return
    this.endTyping()
    const p = this.locate(e.x, e.y)
    if (p) this.events.push({ type: 'click', t: t / 1000, x: p.x, y: p.y, button: BUTTONS[e.button] || 'left' })
  }

  key(e) {
    const t = this.now()
    if (t === null || MODIFIERS.has(e.keycode)) return
    const command = this.mac ? e.metaKey || e.ctrlKey : e.ctrlKey !== e.altKey && (e.ctrlKey || e.altKey)
    if (command) {
      const name = LETTERS[e.keycode]
      if (!name) return
      this.endTyping()
      const keys = [e.ctrlKey && 'Ctrl', e.altKey && (this.mac ? 'Option' : 'Alt'), e.shiftKey && 'Shift', e.metaKey && this.mac && 'Cmd', name].filter(Boolean).join('+')
      this.events.push({ type: 'shortcut', t: t / 1000, keys })
    } else if (ENTER.has(e.keycode)) {
      this.endTyping()
      this.events.push({ type: 'shortcut', t: t / 1000, keys: this.mac ? 'Return' : 'Enter' })
    } else {
      if (this.span && t - this.lastKey > GAP) this.endTyping()
      if (!this.span) {
        this.span = { type: 'typing', t: t / 1000, end: t / 1000 }
        this.events.push(this.span)
      }
      this.span.end = t / 1000
      this.lastKey = t
    }
  }

  endTyping() { this.span = null }
}

module.exports = { InputLog }
