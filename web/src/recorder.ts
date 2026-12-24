import { Uploader, type Crop } from './uploader'

export const canRecord = () => typeof navigator.mediaDevices?.getDisplayMedia === 'function' && typeof MediaRecorder !== 'undefined'

const TYPES = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm', 'video/mp4']

export async function pickScreen(): Promise<MediaStream> {
  return navigator.mediaDevices.getDisplayMedia({
    video: { frameRate: { ideal: 30, max: 30 }, width: { max: 3840 }, height: { max: 2160 } },
    audio: false,
    // Chromium options: keep this tab out of the way and let people switch surfaces.
    ...({ selfBrowserSurface: 'exclude', surfaceSwitching: 'include', monitorTypeSurfaces: 'include' } as object),
  })
}

export class ScreenRecorder {
  readonly uploader: Uploader
  private rec: MediaRecorder
  private mic: MediaStream | null = null
  private startedAt = 0
  private banked = 0
  onended: () => void = () => {}

  constructor(private screen: MediaStream, mic: MediaStream | null, private crop: Crop | null, title: string) {
    this.mic = mic
    const stream = new MediaStream([...screen.getVideoTracks(), ...(mic?.getAudioTracks() ?? [])])
    this.uploader = Uploader.start(title, 'web')
    this.rec = new MediaRecorder(stream, { mimeType: TYPES.find((t) => MediaRecorder.isTypeSupported(t)), videoBitsPerSecond: 6_000_000 })
    this.rec.ondataavailable = (e) => this.uploader.add(e.data)
    screen.getVideoTracks()[0].addEventListener('ended', () => this.onended())
  }

  start() { this.rec.start(1000); this.startedAt = performance.now() }
  get paused() { return this.rec.state === 'paused' }
  get elapsed() { return (this.banked + (this.startedAt ? performance.now() - this.startedAt : 0)) / 1000 }

  togglePause() {
    if (this.rec.state === 'recording') { this.rec.pause(); this.banked += performance.now() - this.startedAt; this.startedAt = 0 }
    else if (this.rec.state === 'paused') { this.rec.resume(); this.startedAt = performance.now() }
  }

  private async halt() {
    if (this.rec.state !== 'inactive') {
      const stopped = new Promise((r) => this.rec.addEventListener('stop', r, { once: true }))
      this.rec.stop()
      await stopped
    }
    for (const s of [this.screen, this.mic]) s?.getTracks().forEach((t) => t.stop())
  }

  async stop() { const length = this.elapsed; await this.halt(); return this.uploader.finish(this.crop, length) }
  async discard() { await this.halt(); await this.uploader.cancel() }
}
