import { ArrowDown, ArrowUp, Camera, Check, Copy, Download, FileText, Film, Lightbulb, Link2, MoreHorizontal, Pencil, Plus, RefreshCw, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router'
import { ago, api, clock, stageLabel, type Doc, type Origin, type Recording, type Step } from '../api'
import { Player, type PlayerHandle } from '../player'
import { Confirm, Dialog, Menu, Rich, Shot, Spinner, useExport, useTitle, useToast } from '../ui'
import { useNavigate } from './router'

const STAGES = ['converting', 'listening', 'finding', 'watching', 'writing', 'captioning']
const newId = () => [...crypto.getRandomValues(new Uint8Array(4))].map((b) => b.toString(16).padStart(2, '0')).join('')

export function Guide() {
  const { id } = useParams()
  const navigate = useNavigate()
  const toast = useToast()
  const [rec, setRec] = useState<Recording | null>(null)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState<Doc | null>(null)
  const exportAs = useExport(`/recordings/${id}`)
  const [saving, setSaving] = useState(false)
  const [dialog, setDialog] = useState<'' | 'delete' | 'retry' | 'share' | 'discard'>('')
  const [step, setStep] = useState(0)
  const player = useRef<PlayerHandle>(null)
  useTitle(rec?.title ?? 'Guide')

  const load = useCallback(() => api<Recording>(`/recordings/${id}`).then((r) => { setRec(r); setError('') }).catch((e) => setError(e.message)), [id])
  useEffect(() => { setRec(null); setDraft(null); load() }, [load])
  const working = rec?.status === 'queued' || rec?.status === 'processing' || rec?.stage === 'rendering'
  useEffect(() => {
    if (!working) return
    const t = setInterval(load, 1800)
    return () => { clearInterval(t); window.dispatchEvent(new Event('guide-finished')) }
  }, [working, load])
  useEffect(() => {
    if (!draft) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [draft])

  if (error && !rec) return <div className="center-page"><h1>Can't open this guide</h1><p className="muted">{error}</p></div>
  if (!rec) return <div className="center-page"><Spinner /></div>
  const base = `/api/recordings/${rec.id}`
  const remove = dialog === 'delete' && <Confirm title="Delete this guide?" body="The recording, screenshots, video and guide are deleted for good. Any share link stops working." action="Delete guide" onClose={() => setDialog('')} onConfirm={async () => { await api(base.slice(4), { method: 'DELETE' }); toast('Guide deleted'); navigate('/', true) }} />

  if (rec.status !== 'ready' || !rec.doc) {
    return (
      <div className="page slim">
        {rec.status === 'failed' ? (
          <div className="card stack"><h1>{rec.title}</h1><p className="alert">{rec.error}</p>
            <div className="row"><button type="button" className="btn primary" onClick={() => api<Recording>(`/recordings/${rec.id}/retry`, { method: 'POST' }).then(setRec).catch((e) => toast(e.message, true))}><RefreshCw size={17} aria-hidden />Try again</button>
              <button type="button" className="btn" onClick={() => setDialog('delete')}><Trash2 size={17} aria-hidden />Delete</button></div></div>
        ) : <Working rec={rec} />}
        {remove}
      </div>
    )
  }

  const doc = draft ?? rec.doc
  const stale = rec.video_rev !== rec.rev
  const patch = (p: Partial<Doc>) => setDraft({ ...doc, ...p })
  const patchStep = (i: number, p: Partial<Step>) => patch({ steps: doc.steps.map((s, j) => (j === i ? { ...s, ...p } : s)) })
  const move = (i: number, d: number) => { const s = [...doc.steps]; const [x] = s.splice(i, 1); s.splice(i + d, 0, x); patch({ steps: s }) }
  const insert = (at: number) => {
    const s = [...doc.steps]
    s.splice(at, 0, { id: newId(), title: 'New step', instruction: '', result: '', tip: '', caption: '', start: null, end: null, shot: null, shot_t: null, marker: null, box: null })
    patch({ steps: s })
  }
  async function save() {
    if (!draft) return
    if (draft.steps.some((s) => !s.title.trim()) || !draft.title.trim()) return toast('Every step, and the guide itself, needs a title.', true)
    setSaving(true)
    try {
      setRec(await api<Recording>(`/recordings/${rec!.id}/doc`, { method: 'PUT', json: { rev: rec!.rev, doc: { ...draft, prerequisites: draft.prerequisites.map((p) => p.trim()).filter(Boolean) } } }))
      setDraft(null); toast('Saved')
    } catch (e) { toast((e as Error).message, true) } finally { setSaving(false) }
  }
  const retake = async (i: number) => {
    const t = player.current?.time() ?? 0
    try {
      const r = await api<{ shot: string; shot_t: number }>(`/recordings/${rec.id}/shots`, { json: { step_id: doc.steps[i].id, t } })
      patchStep(i, { ...r, marker: null, box: null, start: doc.steps[i].start ?? r.shot_t, end: doc.steps[i].end ?? r.shot_t })
    } catch (e) { toast((e as Error).message, true) }
  }

  return (
    <div className="page guide">
      {rec.error && !draft && <div className="banner" role="status"><p>{rec.error}</p><button type="button" className="btn small" onClick={() => setDialog('retry')}>Write it again</button></div>}
      <div className="guide-bar">
        {draft ? (
          <><span className="editing"><Pencil size={16} aria-hidden />Editing</span>
            <div className="page-actions"><button type="button" className="btn" onClick={() => (JSON.stringify(draft) === JSON.stringify(rec.doc) ? setDraft(null) : setDialog('discard'))}>Cancel</button><button type="button" className="btn primary" disabled={saving} onClick={save}><Check size={17} aria-hidden />Save changes</button></div></>
        ) : (
          <><span className="muted">Updated {ago(rec.updated)}</span>
            <div className="page-actions">
              <button type="button" className="btn" onClick={() => setDraft(structuredClone(rec.doc))}><Pencil size={17} aria-hidden />Edit</button>
              <button type="button" className="btn" onClick={() => setDialog('share')}><Link2 size={17} aria-hidden />Share</button>
              <Menu label="Download" className="btn primary" button={<><Download size={17} aria-hidden />Download</>}>
                <button type="button" onClick={() => exportAs('pdf')}><FileText size={18} /><span><b>PDF guide</b><small>Ready to print or send</small></span></button>
                {stale
                  ? <button type="button" disabled={rec.stage === 'rendering'} onClick={() => api<Recording>(`/recordings/${rec.id}/render`, { method: 'POST' }).then(setRec).catch((e) => toast(e.message, true))}><RefreshCw size={18} /><span><b>Update captioned video</b><small>Captions changed since the last render</small></span></button>
                  : <a href={`${base}/files/captioned.mp4?download=true`} download><Film size={18} /><span><b>Captioned video</b><small>MP4 with captions built in</small></span></a>}
                <a href={`${base}/files/video.mp4?download=true`} download><Film size={18} /><span><b>Original video</b><small>MP4 without captions</small></span></a>
                <a href={`${base}/files/captions.srt?download=true`} download><FileText size={18} /><span><b>Caption file</b><small>SRT for YouTube and editors</small></span></a>
                <button type="button" onClick={() => exportAs('markdown')}><FileText size={18} /><span><b>Markdown</b><small>Zip with images, for wikis</small></span></button>
              </Menu>
              <Menu label="More" className="btn square" button={<MoreHorizontal size={19} />}>
                <button type="button" onClick={() => setDialog('retry')}><RefreshCw size={17} />Write it again</button>
                <button type="button" className="bad-text" onClick={() => setDialog('delete')}><Trash2 size={17} />Delete guide</button>
              </Menu>
            </div></>
        )}
      </div>
      {rec.stage === 'rendering' && <div className="banner"><Spinner /><span>Updating the captioned video</span><progress value={rec.progress} max={1} aria-label="Progress" /></div>}
      <div className="guide-cols">
        <aside>
          <Player ref={player} src={`${base}/files/video.mp4`} poster={`${base}/files/poster.jpg`} cues={rec.cues} steps={rec.doc.steps} duration={rec.duration ?? 0} ratio={rec.width / rec.height} onStep={setStep} />
          <nav className="outline" aria-label="Steps"><ol>{doc.steps.map((s, i) => (
            <li key={s.id}>{s.section && <b className="part">{s.section}</b>}<a href={`#step-${i + 1}`} className={i === step ? 'on' : ''} onClick={() => s.start != null && player.current?.seek(s.start - 0.5)}><span>{i + 1}</span>{s.title}{s.start != null && <time>{clock(s.start)}</time>}</a></li>
          ))}</ol></nav>
        </aside>
        <article className="sop">
          {draft ? <EditHead doc={doc} patch={patch} /> : <><Head doc={doc} origin={rec.origin} /><Contents steps={doc.steps} /></>}
          <ol className="steps">
            {doc.steps.map((s, i) => (
              <li key={s.id} id={`step-${i + 1}`} className={s.section ? 'starts-part' : undefined}>
                {s.section && !draft && <h2 className="part">{s.section}</h2>}
                <span className="num">{i + 1}</span>
                {draft ? (
                  <div className="step-edit stack">
                    <div className="step-tools">
                      <button type="button" className="icon-btn" disabled={i === 0} onClick={() => move(i, -1)} aria-label={`Move step ${i + 1} up`}><ArrowUp size={18} /></button>
                      <button type="button" className="icon-btn" disabled={i === doc.steps.length - 1} onClick={() => move(i, 1)} aria-label={`Move step ${i + 1} down`}><ArrowDown size={18} /></button>
                      <button type="button" className="icon-btn" disabled={doc.steps.length === 1} onClick={() => patch({ steps: doc.steps.filter((_, j) => j !== i) })} aria-label={`Delete step ${i + 1}`}><Trash2 size={18} /></button>
                    </div>
                    <label>Section heading<input value={s.section ?? ''} maxLength={120} placeholder="Start a new section here (optional)" onChange={(e) => patchStep(i, { section: e.target.value })} /></label>
                    <label>Title<input value={s.title} maxLength={200} onChange={(e) => patchStep(i, { title: e.target.value })} /></label>
                    <label>Instruction<textarea value={s.instruction} rows={3} maxLength={4000} onChange={(e) => patchStep(i, { instruction: e.target.value })} /><small>Put **two stars** around button names to make them bold</small></label>
                    {s.shot && <Shot step={s} n={i + 1} src={`${base}/files/${s.shot}`} />}
                    <div className="row">
                      <button type="button" className="btn small" onClick={() => retake(i)}><Camera size={16} aria-hidden />Use the current video frame</button>
                      {(s.marker || s.box) && <button type="button" className="btn small" onClick={() => patchStep(i, { marker: null, box: null })}>Remove highlight</button>}
                      {s.shot && <button type="button" className="btn small" onClick={() => patchStep(i, { shot: null, shot_t: null, marker: null, box: null })}>Remove screenshot</button>}
                    </div>
                    <label>Result<input value={s.result} maxLength={1000} onChange={(e) => patchStep(i, { result: e.target.value })} placeholder="What the reader should see (optional)" /></label>
                    <label>Tip<input value={s.tip} maxLength={1000} onChange={(e) => patchStep(i, { tip: e.target.value })} placeholder="A shortcut or warning (optional)" /></label>
                    {s.start != null && <label>Video caption<input value={s.caption} maxLength={240} onChange={(e) => patchStep(i, { caption: e.target.value })} /></label>}
                    <button type="button" className="btn small add" onClick={() => insert(i + 1)}><Plus size={16} aria-hidden />Add a step here</button>
                  </div>
                ) : <StepView s={s} n={i + 1} base={`${base}/files`} onPlay={() => player.current?.seek(s.start! - 0.5, true)} />}
              </li>
            ))}
          </ol>
          {draft ? <label className="stack-label">When you're done<textarea rows={2} value={doc.outcome} maxLength={2000} onChange={(e) => patch({ outcome: e.target.value })} /></label>
            : doc.outcome && <section className="outcome"><h2>When you're done</h2><p><Rich text={doc.outcome} /></p></section>}
        </article>
      </div>
      {remove}
      {dialog === 'discard' && <Confirm title="Discard your changes?" body="The guide goes back to the last saved version." action="Discard changes" onClose={() => setDialog('')} onConfirm={async () => { setDraft(null); setDialog('') }} />}
      {dialog === 'retry' && <Confirm title="Write this guide again?" body="The AI watches the video again and replaces every step, including any edits you made." action="Write it again" onClose={() => setDialog('')} onConfirm={async () => { setRec(await api<Recording>(`/recordings/${rec.id}/retry`, { method: 'POST' })); setDialog('') }} />}
      {dialog === 'share' && <ShareDialog rec={rec} onChange={setRec} onClose={() => setDialog('')} />}
    </div>
  )
}

/** Sections of a long guide, for readers without the step list beside it. */
export function Contents({ steps }: { steps: Step[] }) {
  const parts = steps.flatMap((s, i) => (s.section ? [{ title: s.section, n: i + 1 }] : []))
  if (parts.length < 2) return null
  return <nav className="contents" aria-label="Contents"><h2>Contents</h2><ol>{parts.map((p) => <li key={p.n}><a href={`#step-${p.n}`}>{p.title}</a><small>Step {p.n}</small></li>)}</ol></nav>
}

export function Head({ doc, origin }: { doc: Doc; origin: Origin | null }) {
  return (
    <header className="sop-head">
      <h1>{doc.title}</h1>
      {doc.summary && <p className="lede">{doc.summary}</p>}
      {origin && <p className="apps">Made from the YouTube video <a href={origin.url} target="_blank" rel="noreferrer">{origin.title}</a>{origin.channel && ` by ${origin.channel}`}</p>}
      {doc.apps.length > 0 && <p className="apps">Uses {doc.apps.join(', ')}</p>}
      {doc.purpose && <section><h2>Purpose</h2><p><Rich text={doc.purpose} /></p></section>}
      {doc.prerequisites.length > 0 && <section><h2>Before you start</h2><ul className="ready">{doc.prerequisites.map((p) => <li key={p}><Rich text={p} /></li>)}</ul></section>}
    </header>
  )
}

function EditHead({ doc, patch }: { doc: Doc; patch: (p: Partial<Doc>) => void }) {
  return (
    <div className="stack edit-head">
      <label>Title<input className="title-input" value={doc.title} maxLength={200} onChange={(e) => patch({ title: e.target.value })} /></label>
      <label>Summary<textarea rows={3} value={doc.summary} maxLength={3000} onChange={(e) => patch({ summary: e.target.value })} /></label>
      <label>Purpose<textarea rows={2} value={doc.purpose} maxLength={2000} onChange={(e) => patch({ purpose: e.target.value })} /></label>
      <label>Before you start<textarea rows={Math.max(2, doc.prerequisites.length)} value={doc.prerequisites.join('\n')} onChange={(e) => patch({ prerequisites: e.target.value.split('\n') })} /><small>One item per line</small></label>
    </div>
  )
}

export function StepView({ s, n, base, onPlay }: { s: Step; n: number; base: string; onPlay: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="step">
      <h3>{s.title}{s.start != null && <button type="button" className="time" onClick={onPlay} aria-label={`Play step ${n} at ${clock(s.start)}`}>{clock(s.start)}</button>}</h3>
      {s.instruction && <p><Rich text={s.instruction} /></p>}
      {s.shot && <Shot step={s} n={n} src={`${base}/${s.shot}`} onOpen={() => setOpen(true)} />}
      {s.result && <p className="result"><b>Result:</b> <Rich text={s.result} /></p>}
      {s.tip && <p className="tip"><Lightbulb size={18} aria-hidden /><span><Rich text={s.tip} /></span></p>}
      {open && s.shot && <Dialog wide title={`${n}. ${s.title}`} onClose={() => setOpen(false)}><Shot step={s} n={n} src={`${base}/${s.shot}`} /></Dialog>}
    </div>
  )
}

function timeLeft(eta: number) {
  const min = Math.ceil((eta - Date.now() / 1000) / 60)
  if (min <= 1) return 'About a minute left'
  if (min < 60) return `About ${min} minutes left`
  const h = Math.floor(min / 60), m = Math.round((min % 60) / 5) * 5
  return `About ${h} hour${h === 1 ? '' : 's'}${m ? ` ${m} minutes` : ''} left`
}

function Working({ rec }: { rec: Recording }) {
  const stages = rec.source === 'youtube' ? ['fetching', ...STAGES] : STAGES
  const at = stages.indexOf(rec.stage)
  return (
    <div className="working">
      {rec.poster ? <img src={`/api/recordings/${rec.id}/files/poster.jpg`} alt="" /> : <div className="ph" />}
      <h1>{rec.stage ? stageLabel[rec.stage] : 'Waiting its turn'}</h1>
      <progress value={rec.progress} max={1} aria-label="Progress" />
      {rec.eta != null && <p>{timeLeft(rec.eta)}</p>}
      <ol className="stages">{stages.map((s, i) => <li key={s} className={i < at ? 'done' : i === at ? 'now' : ''}><span>{i < at ? <Check size={13} strokeWidth={3} /> : i + 1}</span>{stageLabel[s]}</li>)}</ol>
      <p className="muted">{(rec.duration ?? 0) > 1200 ? 'Long recordings can take a few hours. You can close this page, and we\'ll notify you when the guide is ready.' : 'You can leave this page. We\'ll notify you when the guide is ready.'}</p>
    </div>
  )
}

function ShareDialog({ rec, onChange, onClose }: { rec: Recording; onChange: (r: Recording) => void; onClose: () => void }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const url = rec.share_token ? `${location.origin}/s/${rec.share_token}` : ''
  const set = async (method: string) => { setBusy(true); try { onChange(await api<Recording>(`/recordings/${rec.id}/share`, { method })) } catch (e) { toast((e as Error).message, true) } setBusy(false) }
  return (
    <Dialog title="Share this guide" onClose={onClose}>
      {url ? (
        <div className="stack">
          <p className="muted">Anyone with this link can view the guide, watch the video and download both. No account needed.</p>
          <div className="copy"><input readOnly value={url} aria-label="Share link" onFocus={(e) => e.target.select()} /><button type="button" className="btn primary" onClick={() => navigator.clipboard.writeText(url).then(() => toast('Link copied'), () => toast('Select the link and copy it.', true))}><Copy size={17} aria-hidden />Copy</button></div>
          <footer><button type="button" className="btn danger-text" disabled={busy} onClick={() => set('DELETE')}><X size={17} aria-hidden />Turn off link</button><a className="btn" href={url} target="_blank" rel="noreferrer">Open</a></footer>
        </div>
      ) : (
        <div className="stack">
          <p className="muted">Create a link that lets anyone view this guide without an account. Check the screenshots for private information first. You can turn the link off at any time.</p>
          <footer><button type="button" className="btn" onClick={onClose}>Cancel</button><button type="button" className="btn primary" disabled={busy} onClick={() => set('POST')}><Link2 size={17} aria-hidden />Create link</button></footer>
        </div>
      )}
    </Dialog>
  )
}
