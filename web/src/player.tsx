import { Captions, CaptionsOff } from 'lucide-react'
import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import type { Cue, Step } from './api'

export type PlayerHandle = { seek: (t: number, play?: boolean) => void; time: () => number }

/** The clean video with live captions, so edits show at once without re-rendering anything. */
export const Player = forwardRef<PlayerHandle, { src: string; poster: string; cues: Cue[]; steps: Step[]; duration: number; ratio: number; onStep?: (i: number) => void }>(
  function Player({ src, poster, cues, steps, duration, ratio, onStep }, ref) {
    const video = useRef<HTMLVideoElement>(null)
    const [t, setT] = useState(0)
    const [on, setOn] = useState(true)
    useImperativeHandle(ref, () => ({
      seek(to, play) { const v = video.current!; v.currentTime = Math.max(0, to); if (play) v.play().catch(() => {}) },
      time: () => video.current?.currentTime ?? 0,
    }))
    const cue = cues.find((c) => t >= c.start && t < c.end)
    const current = useMemo(() => steps.reduce((a, s, i) => (s.start != null && s.start - 0.6 <= t ? i : a), 0), [steps, t])
    const report = useRef(onStep)
    report.current = onStep
    useEffect(() => { report.current?.(current) }, [current])
    return (
      <div className="player">
        <video ref={video} src={src} poster={poster} controls playsInline preload="metadata" style={{ aspectRatio: ratio }} onTimeUpdate={(e) => setT(e.currentTarget.currentTime)} />
        <div className="cap">
          {on ? <p aria-live="off">{cue ? <><span className="num">{cue.n}</span>{cue.text}</> : <span className="cap-idle">Captions show here as the video plays</span>}</p> : <p className="cap-idle">Captions off</p>}
          <button type="button" className="icon-btn" onClick={() => setOn(!on)} aria-pressed={on} aria-label="Captions">{on ? <Captions size={20} /> : <CaptionsOff size={20} />}</button>
        </div>
        {duration > 0 && (
          <div className="ticks">
            {steps.map((s, i) => s.start != null && (
              <button key={s.id} type="button" className={i === current ? 'on' : ''} style={{ left: `${Math.min(99, (s.start / duration) * 100)}%` }} aria-label={`Go to step ${i + 1}: ${s.title}`} title={`${i + 1}. ${s.title}`}
                onClick={() => { video.current!.currentTime = Math.max(0, s.start! - 0.5) }} />
            ))}
          </div>
        )}
      </div>
    )
  },
)
