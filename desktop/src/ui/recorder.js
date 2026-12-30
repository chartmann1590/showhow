'use strict'
let rec, streams = [], stopping = false, aliveInterval = null

let cover = null // where the controls are in the picture, when they can't hide from it
app.on('rec-cover', (c) => { cover = c })

let paper = null, ink
/** Paint over the controls, so the guide isn't about them and nothing ticks in the picture. */
function covered(f) {
  const w = f.displayWidth, h = f.displayHeight
  if (paper?.width !== w || paper.height !== h) { paper = new OffscreenCanvas(w, h); ink = paper.getContext('2d', { alpha: false }) }
  ink.drawImage(f, 0, 0, w, h)
  ink.fillStyle = '#12171f'
  ink.beginPath(); ink.roundRect(cover.x * w, cover.y * h, cover.w * w, cover.h * h, (cover.h * h) / 2); ink.fill()
  const g = new VideoFrame(paper, { timestamp: f.timestamp, duration: f.duration ?? undefined })
  f.close()
  return g
}

/** Crop on this computer, so nothing outside the chosen area is ever saved or sent. Then cover the controls if needed. */
function edited(track, a) {
  const reader = new MediaStreamTrackProcessor({ track }).readable
  const out = new MediaStreamTrackGenerator({ kind: 'video' })
  const even = (v) => Math.floor(v / 2) * 2
  const crop = (f) => {
    const w = Math.max(16, even(f.displayWidth * a.w)), h = Math.max(16, even(f.displayHeight * a.h))
    const r = f.visibleRect
    const x = Math.min(even(f.displayWidth * a.x), f.displayWidth - w), y = Math.min(even(f.displayHeight * a.y), f.displayHeight - h)
    const g = new VideoFrame(f, { visibleRect: { x: r.x + Math.max(0, x), y: r.y + Math.max(0, y), width: w, height: h } })
    f.close()
    return g
  }
  const edit = new TransformStream({ transform(f, c) { const g = a ? crop(f) : f; c.enqueue(cover ? covered(g) : g) } })
  reader.pipeThrough(edit).pipeTo(out.writable).catch(() => {})
  return out
}

app.on('rec-start', async ({ mic, area, screen, cover: spot }) => {
  cover = spot
  try {
    const shot = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 30, max: 30 } }, audio: false })
    streams.push(shot)
    const source = shot.getVideoTracks()[0]
    source.addEventListener('ended', () => { if (!stopping) stop() })
    const tracks = [screen ? edited(source, area) : source]
    if (mic) {
      const m = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      streams.push(m)
      tracks.push(...m.getAudioTracks())
    }
    const type = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus'].find((t) => MediaRecorder.isTypeSupported(t))
    rec = new MediaRecorder(new MediaStream(tracks), { mimeType: type, videoBitsPerSecond: 8_000_000 })
    let queue = Promise.resolve()
    rec.ondataavailable = (e) => { queue = queue.then(async () => { if (e.data.size) app.chunk(new Uint8Array(await e.data.arrayBuffer())) }) }
    rec.onstart = () => app.started()
    rec.onerror = (e) => app.failed(`The screen could not be captured${e.error ? ` (${e.error.name})` : ''}.`)
    rec.onstop = () => queue.then(() => { clearInterval(aliveInterval); streams.forEach((s) => s.getTracks().forEach((t) => t.stop())); app.stopped() })
    rec.start(1000)
    aliveInterval = setInterval(() => app.alive(), 2000)
  } catch (e) {
    app.failed(e.name === 'NotAllowedError' ? 'Showhow needs permission to record the screen. Check your privacy settings.' : `The recording could not start. ${e.message}`)
  }
})
function stop() { stopping = true; if (rec && rec.state !== 'inactive') rec.stop() }
app.on('rec-pause', (p) => { if (rec?.state === (p ? 'recording' : 'paused')) p ? rec.pause() : rec.resume() })
app.on('rec-stop', stop)
