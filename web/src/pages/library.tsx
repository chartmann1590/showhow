import { CircleDot, FileUp, Link2, Search } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { ago, api, clock, stageLabel, type Summary } from '../api'
import { Spinner, useTitle, useToast } from '../ui'
import { Uploader } from '../uploader'

export function Library() {
  useTitle('Guides')
  const [items, setItems] = useState<Summary[] | null>(null)
  const [q, setQ] = useState('')
  const [error, setError] = useState('')
  const active = !!items?.some((r) => r.status === 'queued' || r.status === 'processing')
  const wasActive = useRef(false)

  const load = useCallback(() => api<Summary[]>('/recordings').then((r) => { setItems(r); setError('') }).catch((e) => setError(e.message)), [])
  useEffect(() => {
    load()
    const t = setInterval(() => { if (!document.hidden) load() }, active ? 2500 : 15000)
    return () => clearInterval(t)
  }, [load, active])
  useEffect(() => {
    if (wasActive.current && !active) window.dispatchEvent(new Event('guide-finished'))
    wasActive.current = active
  }, [active])

  const shown = items?.filter((r) => r.title.toLowerCase().includes(q.trim().toLowerCase())) ?? []
  return (
    <div className="page">
      <div className="page-head">
        <h1>Guides</h1>
        {!!items?.length && (
          <div className="page-actions">
            <label className="search"><Search size={18} aria-hidden /><input type="search" placeholder="Search guides" aria-label="Search guides" value={q} onChange={(e) => setQ(e.target.value)} /></label>
            <UploadButton />
          </div>
        )}
      </div>
      {error && <p className="alert" role="alert">{error}</p>}
      {!items && !error && <div className="center-page small"><Spinner /></div>}
      {items && !items.length && <Empty />}
      {!!items?.length && !shown.length && <p className="muted">No guides match "{q}".</p>}
      <ul className="grid">{shown.map((r) => <Card key={r.id} r={r} />)}</ul>
    </div>
  )
}

function Card({ r }: { r: Summary }) {
  const working = r.status === 'queued' || r.status === 'processing'
  return (
    <li>
      <Link to={`/r/${r.id}`} className="guide-card">
        <div className="thumb">
          {r.poster && <img src={`/api/recordings/${r.id}/files/poster.jpg`} alt="" loading="lazy" />}
          {r.duration != null && !working && <span className="len">{clock(r.duration)}</span>}
          {working && <div className="thumb-work"><span>{stageLabel[r.stage]}</span><progress value={r.progress} max={1} aria-label="Progress" /></div>}
        </div>
        <h2>{r.title}</h2>
        <p>
          {r.status === 'failed' ? <span className="bad-text">Needs attention</span> : r.steps != null && !working ? `${r.steps} step${r.steps === 1 ? '' : 's'}` : 'In progress'}
          <span>{ago(r.created)}</span>
          {r.shared && <Link2 size={15} aria-label="Shared by link" />}
        </p>
      </Link>
    </li>
  )
}

function Empty() {
  return (
    <div className="empty">
      <ol className="empty-steps">
        <li><span>1</span><b>Record a task</b>Share your screen, a window or part of it, and do the task as you normally would.</li>
        <li><span>2</span><b>Let it write</b>Your own AI server watches the recording, picks out each step and writes it up.</li>
        <li><span>3</span><b>Share the guide</b>Download a PDF or a captioned video, or send a link.</li>
      </ol>
      <div className="row"><Link to="/record" className="btn record big"><CircleDot size={18} aria-hidden />Record your first guide</Link><UploadButton big /></div>
      <p className="muted">Prefer an app? <Link to="/download">Get Showhow for Windows or Mac</Link>.</p>
    </div>
  )
}

export function UploadButton({ big }: { big?: boolean }) {
  const [pct, setPct] = useState<number | null>(null)
  const toast = useToast()
  const navigate = useNavigate()
  const input = useRef<HTMLInputElement>(null)
  async function upload(file: File) {
    setPct(0)
    const up = Uploader.start(file.name.replace(/\.[^.]+$/, '').slice(0, 120), 'upload')
    up.onprogress = () => setPct(Math.round((up.sent / file.size) * 100))
    up.add(file)
    try { navigate(`/r/${await up.finish(null)}`) } catch (e) { toast((e as Error).message, true); setPct(null) }
  }
  return (
    <>
      <input ref={input} type="file" hidden accept="video/webm,video/mp4,video/quicktime,.mkv" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) upload(f) }} />
      <button type="button" className={big ? 'btn big' : 'btn'} disabled={pct !== null} onClick={() => input.current?.click()}><FileUp size={18} aria-hidden />{pct === null ? 'Upload a video' : `Uploading ${pct}%`}</button>
    </>
  )
}
