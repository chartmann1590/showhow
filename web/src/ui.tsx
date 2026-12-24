import { AlertCircle, Check, X } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, type Session, type Step, type User } from './api'

export const SessionContext = createContext<{ session: Session; reload: () => Promise<void> }>(null!)
export const useSession = () => useContext(SessionContext)
export const useUser = () => useContext(SessionContext).session.user as User

export function Logo({ size = 28, word = true }: { size?: number; word?: boolean }) {
  return (
    <span className="logo">
      <img src="/icon.svg" width={size} height={size} alt={word ? '' : 'Showhow'} />
      {word && <span>Showhow</span>}
    </span>
  )
}

export function Spinner({ label = 'Loading' }: { label?: string }) {
  return <span className="spinner" role="status" aria-label={label} />
}

/** Bold is the only formatting guides use. Text stays text; nothing is parsed as HTML. */
export function Rich({ text }: { text: string }) {
  return <>{text.split(/(\*\*.+?\*\*)/g).map((p, i) => (p.startsWith('**') && p.length > 4 ? <strong key={i}>{p.slice(2, -2)}</strong> : p))}</>
}

export function Shot({ step, n, src, onOpen }: { step: Step; n: number; src: string; onOpen?: () => void }) {
  const inner = (
    <>
      <img src={src} alt={`Screenshot for step ${n}: ${step.title}`} loading="lazy" />
      {step.marker && <span className="ring" style={{ left: `${step.marker[0] * 100}%`, top: `${step.marker[1] * 100}%` }} />}
      {!step.marker && step.box && (
        <span className="area" style={{ left: `${step.box[0] * 100}%`, top: `${step.box[1] * 100}%`, width: `${step.box[2] * 100}%`, height: `${step.box[3] * 100}%` }} />
      )}
    </>
  )
  return onOpen ? <button type="button" className="shot" onClick={onOpen} aria-label={`Enlarge the screenshot for step ${n}`}>{inner}</button> : <div className="shot">{inner}</div>
}

// ----------------------------------------------------------------- toasts
type Toast = { id: number; text: string; bad?: boolean }
const ToastContext = createContext<(text: string, bad?: boolean) => void>(() => {})
export const useToast = () => useContext(ToastContext)

export function Toasts({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const next = useRef(1)
  const push = useCallback((text: string, bad?: boolean) => {
    const id = next.current++
    setItems((l) => [...l.slice(-2), { id, text, bad }])
    setTimeout(() => setItems((l) => l.filter((t) => t.id !== id)), bad ? 7000 : 3500)
  }, [])
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={t.bad ? 'toast bad' : 'toast'}>
            {t.bad ? <AlertCircle size={18} aria-hidden /> : <Check size={18} aria-hidden />}{t.text}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

// ---------------------------------------------------------------- dialogs
export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current!
    if (!d.open) d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog ref={ref} className={wide ? 'dialog wide' : 'dialog'} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose() }}
      onMouseDown={(e) => { if (e.target === ref.current) onClose() }}>
      <div className="dialog-body">
        <header><h2>{title}</h2><button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><X size={20} /></button></header>
        {children}
      </div>
    </dialog>
  )
}

export function Confirm({ title, body, action, onConfirm, onClose }: { title: string; body: string; action: string; onConfirm: () => Promise<unknown>; onClose: () => void }) {
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  return (
    <Dialog title={title} onClose={onClose}>
      <p className="muted">{body}</p>
      <footer>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="button" className="btn danger" disabled={busy} onClick={async () => {
          setBusy(true)
          try { await onConfirm() } catch (e) { toast((e as Error).message, true); setBusy(false) }
        }}>{action}</button>
      </footer>
    </Dialog>
  )
}

export function Menu({ label, button, children, className = 'btn' }: { label: string; button: ReactNode; children: ReactNode; className?: string }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); trigger.current?.focus() } }
    document.addEventListener('pointerdown', away)
    document.addEventListener('keydown', key)
    return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key) }
  }, [open])
  return (
    <div className="menu-wrap" ref={box}>
      <button ref={trigger} type="button" className={className} aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}>{button}</button>
      {open && <div className="menu" onClick={(e) => { if ((e.target as HTMLElement).closest('a,button')) setOpen(false) }}>{children}</div>}
    </div>
  )
}

export function Switch({ checked, onChange, label, hint, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string; disabled?: boolean }) {
  return (
    <label className="switch-row">
      <span><b>{label}</b>{hint && <small>{hint}</small>}</span>
      <input type="checkbox" role="switch" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
    </label>
  )
}

export function useTitle(title: string) {
  useEffect(() => { document.title = title ? `${title} · Showhow` : 'Showhow' }, [title])
}

/** Download an export. Long guides take minutes to lay out, so ask until the file is ready instead of holding one request open. */
export function useExport(base: string) {
  const toast = useToast()
  return async (kind: 'pdf' | 'markdown') => {
    try {
      for (let told = false; !(await api<{ ready: boolean }>(`${base}/export/${kind}?check=true`)).ready;) {
        if (!told) toast('Preparing your file. The download starts by itself.')
        told = true
      }
      const a = document.createElement('a')
      a.href = `/api${base}/export/${kind}`
      a.download = ''
      a.click()
    } catch (e) { toast((e as Error).message, true) }
  }
}
