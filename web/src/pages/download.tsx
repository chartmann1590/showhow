import { Download as Down } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../api'
import { Spinner, useTitle } from '../ui'

type File = { system: 'windows' | 'mac'; arch: 'x64' | 'arm64'; version: string; name: string; size: number }
const isMac = /Mac/.test(navigator.userAgent) && navigator.maxTouchPoints < 2
const archName = (f: File) => (f.system === 'mac' ? (f.arch === 'arm64' ? 'Apple silicon' : 'Intel') : f.arch === 'arm64' ? 'ARM' : '64-bit')

export function Download() {
  useTitle('Desktop app')
  const [data, setData] = useState<{ files: File[]; releases: string } | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { api<{ files: File[]; releases: string }>('/downloads').then(setData).catch((e) => setError(e.message)) }, [])
  const systems = (isMac ? ['mac', 'windows'] : ['windows', 'mac']) as File['system'][]
  return (
    <div className="page">
      <div className="download-hero">
        <div>
          <h1>Showhow for your desktop</h1>
          <p className="lede">Start from the tray or a shortcut, frame exactly what you need, and get sharper steps. The app sees where you click, so every screenshot points at the right button.</p>
        </div>
        <img src="/desktop-app.png" alt="The Showhow desktop app, ready to record a screen" width={760} height={560} />
      </div>
      {error && <p className="alert">{error}</p>}
      {!data && !error && <Spinner />}
      {data && (
        <div className="platforms">
          {systems.map((s) => {
            const files = data.files.filter((f) => f.system === s).sort((a, b) => (s === 'mac' ? a.arch.localeCompare(b.arch) : b.arch.localeCompare(a.arch)))
            return (
              <section className="card stack" key={s}>
                <h2>{s === 'mac' ? 'Mac' : 'Windows'}</h2>
                <p className="muted">{s === 'mac' ? 'macOS 13 or later' : 'Windows 10 or 11'}{files[0] && `, version ${files[0].version}`}</p>
                {files.map((f, i) => (
                  <a key={f.name} className={i === 0 && s === systems[0] ? 'btn primary big' : 'btn big'} href={`/api/downloads/${f.name}`} download>
                    <Down size={18} aria-hidden />{archName(f)}<small>{Math.round(f.size / 1048576)} MB</small>
                  </a>
                ))}
                {!files.length && <a className="btn big" href={data.releases} target="_blank" rel="noreferrer">See releases on GitHub</a>}
                <details><summary>First time opening it</summary>
                  {s === 'mac'
                    ? <p>The app isn't notarized by Apple yet. Open it once, then go to System Settings, Privacy &amp; Security, and choose Open Anyway. macOS will also ask for Screen Recording and Accessibility access. Accessibility is what lets it see clicks.</p>
                    : <p>The app isn't signed with a paid certificate yet, so Windows may show "Windows protected your PC". Choose More info, then Run anyway.</p>}
                </details>
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}
