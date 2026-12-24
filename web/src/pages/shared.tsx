import { LegalLinks } from './legal'
import { Download, FileText, Film } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router'
import { api, type Cue, type Doc, type Origin } from '../api'
import { Player, type PlayerHandle } from '../player'
import { Logo, Menu, Rich, Spinner, useExport, useTitle } from '../ui'
import { Contents, Head, StepView } from './guide'

type SharedGuide = { title: string; doc: Doc; origin: Origin | null; duration: number; updated: number; width: number; height: number; cues: Cue[]; author: string }

export function Shared() {
  const { token } = useParams()
  const [g, setG] = useState<SharedGuide | null>(null)
  const [error, setError] = useState('')
  const player = useRef<PlayerHandle>(null)
  const exportAs = useExport(`/share/${token}`)
  useTitle(g?.title ?? 'Shared guide')
  useEffect(() => { api<SharedGuide>(`/share/${token}`).then(setG).catch((e) => setError(e.message)) }, [token])
  if (error) return <div className="center-page"><Logo size={34} /><h1>This guide isn't available</h1><p className="muted">{error}</p></div>
  if (!g) return <div className="center-page"><Spinner /></div>
  const base = `/api/share/${token}`
  return (
    <>
      <header className="topbar"><div className="topbar-in"><Logo /><div className="topbar-end">
        <Menu label="Download" className="btn primary" button={<><Download size={17} aria-hidden />Download</>}>
          <button type="button" onClick={() => exportAs('pdf')}><FileText size={18} /><span><b>PDF guide</b><small>Ready to print or send</small></span></button>
          <a href={`${base}/files/captioned.mp4?download=true`} download><Film size={18} /><span><b>Captioned video</b><small>MP4 with captions built in</small></span></a>
        </Menu></div></div></header>
      <main className="page shared">
        <p className="muted">By {g.author}, updated {new Date(g.updated * 1000).toLocaleDateString(undefined, { dateStyle: 'long' })}</p>
        <article className="sop">
          <Head doc={g.doc} origin={g.origin} />
          <Player ref={player} src={`${base}/files/video.mp4`} poster={`${base}/files/poster.jpg`} cues={g.cues} steps={g.doc.steps} duration={g.duration} ratio={g.width / g.height} />
          <Contents steps={g.doc.steps} />
          <ol className="steps">{g.doc.steps.map((s, i) => (
            <li key={s.id} id={`step-${i + 1}`} className={s.section ? 'starts-part' : undefined}>{s.section && <h2 className="part">{s.section}</h2>}<span className="num">{i + 1}</span>
              <StepView s={s} n={i + 1} base={`${base}/files`} onPlay={() => { player.current?.seek(s.start! - 0.5, true); document.querySelector('.player')?.scrollIntoView({ behavior: 'smooth', block: 'center' }) }} /></li>
          ))}</ol>
          {g.doc.outcome && <section className="outcome"><h2>When you're done</h2><p><Rich text={g.doc.outcome} /></p></section>}
        </article>
      </main>
      <LegalLinks />
    </>
  )
}
