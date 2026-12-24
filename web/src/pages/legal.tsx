import type { ReactNode } from 'react'
import { Link } from 'react-router'
import privacy from '../../../PRIVACY.md?raw'
import terms from '../../../TERMS.md?raw'
import { Logo, useTitle } from '../ui'

const LICENSE = 'https://github.com/chartmann1590/showhow/blob/main/LICENSE'
const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')

/** Bold, italics and links: all these two documents use. */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))/).map((t, i) => {
    if (t.startsWith('**')) return <strong key={i}>{t.slice(2, -2)}</strong>
    if (t.startsWith('*') && t.length > 2) return <em key={i}>{t.slice(1, -1)}</em>
    const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(t)
    return link ? <a key={i} href={link[2] === 'LICENSE' ? LICENSE : link[2]}>{link[1]}</a> : t
  })
}

function block(b: string, i: number): ReactNode {
  if (b.startsWith('## ')) return <h2 key={i} id={slug(b.slice(3))}>{b.slice(3)}</h2>
  if (b.startsWith('- ')) return <ul key={i}>{b.split('\n').map((l) => <li key={l}>{inline(l.slice(2))}</li>)}</ul>
  if (b.startsWith('|')) {
    const [head, , ...rows] = b.split('\n').map((r) => r.split('|').slice(1, -1).map((c) => c.trim()))
    return <div className="table-wrap" key={i}><table><thead><tr>{head.map((c) => <th key={c}>{c}</th>)}</tr></thead><tbody>{rows.map((r) => <tr key={r[0]}>{r.map((c) => <td key={c}>{inline(c)}</td>)}</tr>)}</tbody></table></div>
  }
  return <p key={i}>{inline(b.replace(/\n/g, ' '))}</p>
}

function Doc({ source }: { source: string }) {
  const [title, ...blocks] = source.replace(/\r/g, '').trim().split(/\n{2,}/)
  const name = title.replace('# ', '')
  useTitle(name)
  return (
    <div className="legal">
      <header><Link to="/" aria-label="Showhow home"><Logo /></Link></header>
      <main>
        <h1>{name}</h1>
        <nav aria-label="On this page"><b>On this page</b><ol>{blocks.filter((b) => b.startsWith('## ')).map((b) => <li key={b}><a href={`#${slug(b.slice(3))}`}>{b.slice(3)}</a></li>)}</ol></nav>
        {blocks.map(block)}
      </main>
      <LegalLinks />
    </div>
  )
}

export const Privacy = () => <Doc source={privacy} />
export const Terms = () => <Doc source={terms} />
export const LegalLinks = () => <footer className="legal-links"><Link to="/privacy">Privacy</Link><Link to="/terms">Terms</Link></footer>
