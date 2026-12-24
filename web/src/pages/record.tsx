import { AppWindow, Crop as CropIcon, Mic, MicOff, Pause, Play, Square, Trash2 } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type PointerEvent as PE } from 'react'
import { createPortal } from 'react-dom'
import { useBlocker, useNavigate } from './router'
import { clock } from '../api'
import { canRecord, pickScreen, ScreenRecorder } from '../recorder'
import { Confirm, useTitle, useToast } from '../ui'
import type { Crop } from '../uploader'
import { UploadButton } from './library'

type Phase = 'setup' | 'frame' | 'count' | 'live' | 'saving'

export function Record() {
  useTitle('Record')
  const toast = useToast()
  const navigate = useNavigate()
  const [phase, setPhase] = useState<Phase>('setup')
  const [title, setTitle] = useState('')
  const [useMic, setUseMic] = useState(false)
  const [area, setArea] = useState(false)
  const [crop, setCrop] = useState<Crop | null>(null)
  const [stream, setStream] = useState<MediaStream | null>(null)
  const [count, setCount] = useState(3)
  const [, tick] = useState(0)
  const [asking, setAsking] = useState(false)
  const [pip, setPip] = useState<Window | null>(null)
  const rec = useRef<ScreenRecorder | null>(null)
  const mic = useRef<MediaStream | null>(null)
  const live = phase === 'live' || phase === 'saving'
  useBlocker(live)

  const release = useCallback(() => {
    stream?.getTracks().forEach((t) => t.stop())
    mic.current?.getTracks().forEach((t) => t.stop())
    mic.current = null
    setStream(null); setCrop(null); setPhase('setup')
  }, [stream])

  async function choose() {
    let s: MediaStream
    try { s = await pickScreen() } catch (e) {
      if ((e as Error).name !== 'NotAllowedError') toast("The browser couldn't start screen sharing.", true)
      return
    }
    if (useMic) {
      try { mic.current = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }) } catch {
        s.getTracks().forEach((t) => t.stop())
        toast('Microphone access is blocked. Allow it, or turn narration off.', true)
        return
      }
    }
    setStream(s)
    if (area) { setCrop({ x: 0.1, y: 0.1, w: 0.8, h: 0.8 }); setPhase('frame') } else setPhase('count')
  }

  // Sharing can be stopped from the browser's own bar before recording begins.
  useEffect(() => {
    if (!stream || live) return
    const t = stream.getVideoTracks()[0]
    t.addEventListener('ended', release)
    return () => t.removeEventListener('ended', release)
  }, [stream, live, release])

  useEffect(() => {
    if (phase !== 'count') return
    setCount(3)
    const t = setInterval(() => setCount((c) => c - 1), 1000)
    return () => clearInterval(t)
  }, [phase])

  const stop = useCallback(async () => {
    const r = rec.current
    if (!r) return
    rec.current = null
    setPhase('saving')
    pip?.close(); setPip(null)
    try { const id = await r.stop(); setPhase('setup'); navigate(`/r/${id}`, true) } catch (e) { toast((e as Error).message, true); release() }
  }, [navigate, pip, release, toast])
  const stopRef = useRef(stop)
  stopRef.current = stop

  useEffect(() => {
    if (phase !== 'count' || count > 0 || !stream) return
    const r = new ScreenRecorder(stream, mic.current, crop, title.trim())
    r.onended = () => stopRef.current()
    r.uploader.done.catch((e) => { toast(e.message, true) })
    r.start()
    rec.current = r
    setPhase('live')
  }, [phase, count, stream, crop, title, toast])

  useEffect(() => {
    if (phase !== 'live') return
    const t = setInterval(() => { tick((n) => n + 1); document.title = `● ${clock(rec.current?.elapsed ?? 0)} Recording` }, 500)
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => { clearInterval(t); window.removeEventListener('beforeunload', warn); document.title = 'Showhow' }
  }, [phase])

  async function popOut() {
    const dpip = (window as unknown as { documentPictureInPicture?: { requestWindow(o: object): Promise<Window> } }).documentPictureInPicture
    if (!dpip) return
    const w = await dpip.requestWindow({ width: 300, height: 84 })
    for (const s of document.querySelectorAll('style,link[rel=stylesheet]')) w.document.head.append(s.cloneNode(true))
    w.document.body.className = 'pip'
    w.addEventListener('pagehide', () => setPip(null))
    setPip(w)
  }

  const r = rec.current
  const controls = r && (
    <div className="hud">
      <span className={r.paused ? 'dot paused' : 'dot'} /><time>{clock(r.elapsed)}</time>
      <button type="button" className="icon-btn" onClick={() => { r.togglePause(); tick((n) => n + 1) }} aria-label={r.paused ? 'Resume' : 'Pause'}>{r.paused ? <Play size={20} /> : <Pause size={20} />}</button>
      <button type="button" className="btn record" onClick={stop}><Square size={15} fill="currentColor" aria-hidden />Finish</button>
    </div>
  )

  if (!canRecord()) {
    return (
      <div className="page slim">
        <h1>Record on a computer</h1>
        <p className="muted">This browser can't record the screen. Open Showhow on a computer, use the desktop app, or upload a screen recording you already have.</p>
        <div className="row"><UploadButton big /></div>
      </div>
    )
  }

  return (
    <div className={phase === 'frame' ? 'page' : 'page slim'}>
      {phase === 'setup' && (
        <>
          <h1>New recording</h1>
          <div className="stack card">
            <label>Name<input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} placeholder="Leave blank to name it automatically" /></label>
            <fieldset className="choices">
              <legend>What to record</legend>
              <label className={area ? '' : 'on'}><input type="radio" name="what" checked={!area} onChange={() => setArea(false)} /><AppWindow size={22} aria-hidden /><b>Screen, window or tab</b><small>Everything you pick next</small></label>
              <label className={area ? 'on' : ''}><input type="radio" name="what" checked={area} onChange={() => setArea(true)} /><CropIcon size={22} aria-hidden /><b>Part of the screen</b><small>Pick a source, then drag a frame</small></label>
            </fieldset>
            <label className="switch-row">
              <span className="with-icon">{useMic ? <Mic size={20} aria-hidden /> : <MicOff size={20} aria-hidden />}<span><b>Narrate with the microphone</b><small>What you say helps explain each step</small></span></span>
              <input type="checkbox" role="switch" checked={useMic} onChange={(e) => setUseMic(e.target.checked)} />
            </label>
            <button type="button" className="btn record big" onClick={choose}>Choose what to share</button>
          </div>
          <p className="muted small-print">The recording goes only to this server and its own AI. The desktop app also notices where you click, which makes steps more exact.</p>
        </>
      )}
      {phase === 'frame' && stream && crop && (
        <>
          <div className="page-head"><div><h1>Frame the area</h1><p className="muted">Drag inside the frame to move it, or its corners to resize. Anything outside is deleted on the server.</p></div>
            <div className="page-actions"><button type="button" className="btn" onClick={release}>Cancel</button><button type="button" className="btn record" onClick={() => setPhase('count')}>Start recording</button></div></div>
          <Framer stream={stream} crop={crop} onChange={setCrop} />
        </>
      )}
      {phase === 'count' && <div className="center-page"><div className="count" key={count}>{Math.max(1, count)}</div><p className="muted">Switch to what you're recording</p><button type="button" className="btn" onClick={release}>Cancel</button></div>}
      {phase === 'live' && (
        <div className="center-page">
          <h1>Recording</h1>
          <p className="muted">Do the task at your normal pace. Pause briefly after each action so every step is clear.</p>
          {pip ? createPortal(controls, pip.document.body) : controls}
          <div className="row">
            {'documentPictureInPicture' in window && !pip && <button type="button" className="btn" onClick={popOut}>Float the controls</button>}
            <button type="button" className="btn" onClick={() => setAsking(true)}><Trash2 size={17} aria-hidden />Discard</button>
          </div>
        </div>
      )}
      {phase === 'saving' && <div className="center-page"><span className="spinner" /><h1>Saving your recording</h1><p className="muted">Keep this tab open until the upload finishes.</p></div>}
      {asking && <Confirm title="Discard this recording?" body="It will be deleted and can't be recovered." action="Discard" onClose={() => setAsking(false)}
        onConfirm={async () => { const x = rec.current; rec.current = null; setAsking(false); pip?.close(); await x?.discard(); release() }} />}
    </div>
  )
}

function Framer({ stream, crop, onChange }: { stream: MediaStream; crop: Crop; onChange: (c: Crop) => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const drag = useRef<{ mode: string; x: number; y: number; c: Crop } | null>(null)
  useEffect(() => { video.current!.srcObject = stream }, [stream])
  const MIN = 0.08
  const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v))

  function apply(mode: string, dx: number, dy: number, c: Crop): Crop {
    if (mode === 'move') return { ...c, x: clamp(c.x + dx, 0, 1 - c.w), y: clamp(c.y + dy, 0, 1 - c.h) }
    let { x, y, w, h } = c
    if (mode.includes('w')) { const nx = clamp(x + dx, 0, x + w - MIN); w += x - nx; x = nx }
    if (mode.includes('e')) w = clamp(w + dx, MIN, 1 - x)
    if (mode.includes('n')) { const ny = clamp(y + dy, 0, y + h - MIN); h += y - ny; y = ny }
    if (mode.includes('s')) h = clamp(h + dy, MIN, 1 - y)
    return { x, y, w, h }
  }
  const down = (mode: string) => (e: PE) => { e.stopPropagation(); (e.target as HTMLElement).setPointerCapture(e.pointerId); drag.current = { mode, x: e.clientX, y: e.clientY, c: crop } }
  const move = (e: PE) => {
    const d = drag.current
    if (!d) return
    const r = box.current!.getBoundingClientRect()
    onChange(apply(d.mode, (e.clientX - d.x) / r.width, (e.clientY - d.y) / r.height, d.c))
  }
  const pct = (v: number) => `${v * 100}%`
  return (
    <div className="framer" ref={box} onPointerMove={move} onPointerUp={() => { drag.current = null }}>
      <video ref={video} autoPlay muted playsInline />
      <div className="frame" tabIndex={0} role="group" aria-label="Recorded area. Arrow keys move it, Shift and arrow keys resize it." style={{ left: pct(crop.x), top: pct(crop.y), width: pct(crop.w), height: pct(crop.h) }} onPointerDown={down('move')}
        onKeyDown={(e) => {
          const s = 0.01
          const d = { ArrowLeft: [-s, 0], ArrowRight: [s, 0], ArrowUp: [0, -s], ArrowDown: [0, s] }[e.key]
          if (d) { e.preventDefault(); onChange(apply(e.shiftKey ? 'se' : 'move', d[0], d[1], crop)) }
        }}>
        {['nw', 'ne', 'sw', 'se'].map((m) => <i key={m} className={m} onPointerDown={down(m)} />)}
      </div>
    </div>
  )
}
