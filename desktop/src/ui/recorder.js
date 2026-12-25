'use strict'
let rec, streams = [], stopping = false, aliveInterval = null

/** Crop on this computer, so nothing outside the chosen area is ever saved or sent. */
function cropped(track, a) {
  const reader = new MediaStreamTrackProcessor({ track }).readable
  const out = new MediaStreamTrackGenerator({ kind: 'video' })
  const even = (v) => Math.floor(v / 2) * 2
  const crop = new TransformStream({
    transform(f, c) {
      const w = Math.max(16, even(f.displayWidth * a.w)), h = Math.max(16, even(f.displayHeight * a.h))
      const r = f.visibleRect
      const x = Math.min(even(f.displayWidth * a.x), f.displayWidth - w), y = Math.min(even(f.displayHeight * a.y), f.displayHeight - h)
      c.enqueue(new VideoFrame(f, { visibleRect: { x: r.x + Math.max(0, x), y: r.y + Math.max(0, y), width: w, height: h } }))
      f.close()
    },
  })
  reader.pipeThrough(crop).pipeTo(out.writable).catch(() => {})
  return out
}

app.on('rec-start', async ({ mic, area }) => {
  try {
    const shot = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 30, max: 30 } }, audio: false })
    streams.push(shot)
    const source = shot.getVideoTracks()[0]
    source.addEventListener('ended', () => { if (!stopping) stop() })
    const tracks = [area ? cropped(source, area) : source]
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
