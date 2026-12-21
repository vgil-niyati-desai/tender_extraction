import { createContext, useContext, useState } from 'react'
import { amountHint, asArray, humanize, isEmpty, reasonLabel, str } from '../lib/format.js'
import { refCode, refTitle } from '../lib/docs.js'

export const AnalysisContext = createContext({
  jobId: null, job: null, view: null, desk: null, focus: null, printAll: false, files: null,
  openSource: () => {}, sectionHref: () => '#', deskActions: null,
})

export const useAnalysis = () => useContext(AnalysisContext)

const PATHS = {
  chevron: 'M9 6l6 6-6 6',
  down: 'M6 9l6 6 6-6',
  left: 'M15 6l-6 6 6 6',
  search: 'M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14zM20 20l-4-4',
  file: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5',
  external: 'M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5',
  alert: 'M12 3l9.5 17h-19zM12 10v4M12 17.5v.5',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  checkCircle: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM8 12.5l3 3 5-6',
  circle: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z',
  xCircle: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM9 9l6 6M15 9l-6 6',
  clock: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM12 7v5l3 2',
  calendar: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4',
  scale: 'M12 3v18M5 7h14M5 7l-3 7a4 4 0 0 0 6 0zM19 7l-3 7a4 4 0 0 0 6 0zM8 21h8',
  users: 'M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21a7 7 0 0 1 14 0M17 3.5a4 4 0 0 1 0 7.5M22 21a6 6 0 0 0-4-5.6',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 8v4l3 2',
  flag: 'M5 21V4M5 4h11l-2 4 2 4H5',
  download: 'M12 4v11M7 10l5 5 5-5M5 20h14',
  printer: 'M7 9V3h10v6M7 17H5a2 2 0 0 1-2-2v-4a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2h-2M7 14h10v7H7z',
  home: 'M3 11l9-8 9 8M5 10v10h14V10',
  info: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM12 11v6M12 7.5v.5',
  x: 'M6 6l12 12M18 6L6 18',
  grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  gauge: 'M12 14l4-4M4 18a9 9 0 1 1 16 0',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  wallet: 'M4 7h15a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h12M16 13h2',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
  gavel: 'M14 4l6 6M11 7l6 6M8 10l6-6M4 20l8-8M17 16v4h4',
  plus: 'M12 5v14M5 12h14',
  doc: 'M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6',
  logbook: 'M6 3h12v18H6zM9 7h6M9 11h6M9 15h4',
  menu: 'M4 6h16M4 12h16M4 18h16',
  collapse: 'M15 6l-6 6 6 6M20 4v16',
  expand: 'M9 6l6 6-6 6M4 4v16',
  target: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM12 11.5v1',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0',
  upload: 'M12 20V9M7 14l5-5 5 5M5 4h14',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  layers: 'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',
  sliders: 'M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M14 4v4M8 10v4M16 16v4',
}

export function Icon({ name, size = 16, className = '', title }) {
  return (
    <svg className={`icon ${className}`} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden={title ? undefined : true} role={title ? 'img' : undefined}>
      {title && <title>{title}</title>}
      <path d={PATHS[name] || PATHS.info} />
    </svg>
  )
}

/** Status chip in the iTES tones: ok, warn, bad, info, muted, amend. */
export function Chip({ children, tone = 'muted', title, icon, className = '' }) {
  return (
    <span className={`chip tone-${tone} ${className}`} title={title}>
      {icon && <Icon name={icon} size={12} />}
      {children}
    </span>
  )
}

/** Shown only where a person should look; verified items stay quiet. */
export function CheckFlag({ confidence, inline = false }) {
  if (confidence?.status !== 'review') return null
  const reasons = asArray(confidence.reasons).map(reasonLabel)
  return (
    <span className={`check-flag ${inline ? 'inline' : ''}`} title="The analysis could not confirm this against the tender's text">
      <Icon name="flag" size={12} />Check this{reasons.length ? `: ${reasons.join('; ')}` : ''}
    </span>
  )
}

export function AmendedChip({ subject, by, label = 'Amended' }) {
  const { sectionHref } = useAnalysis()
  if (!subject && !by) return null
  if (!subject) return <Chip tone="amend" icon="history" title={by ? `Changed by ${by}` : 'Changed by an amendment'}>{label}</Chip>
  return (
    <a className="chip tone-amend chip-link" href={sectionHref('amendments', subject)} title="See what the amendments changed"
      onClick={(e) => e.stopPropagation()}>
      <Icon name="history" size={12} />{label}
    </a>
  )
}

/** Source references as short document codes ("RFP p.12", "A1 p.1"); a click opens the page beside the content. */
export function SourceChips({ refs, max = 3, label = false }) {
  const { openSource, view } = useAnalysis()
  const list = asArray(refs).filter((r) => r && (r.file || r.page || r.label))
  if (!list.length) return null
  return (
    <span className="src-chips">
      {label && <span className="src-label">Source</span>}
      {list.slice(0, max).map((r, i) => (
        <button key={i} type="button" className="src-chip" title={`Open ${refTitle(r, view?.docs)}`}
          onClick={(e) => { e.stopPropagation(); openSource(r) }}>
          <Icon name="file" size={12} />{refCode(r, view?.docs)}
        </button>
      ))}
      {list.length > max && <span className="muted small">+{list.length - max}</span>}
    </span>
  )
}

export function Empty({ children, icon = 'info' }) {
  return <div className="empty"><Icon name={icon} size={18} /><span>{children}</span></div>
}

/** One short line under the page title saying what the screen is and how it relates to the tender. */
export function Lead({ children }) {
  return <p className="screen-lead">{children}</p>
}

export function Card({ title, children, actions, className = '', id, count, sub }) {
  return (
    <section className={`card ${className}`} id={id}>
      {(title || actions) && (
        <div className="card-head">
          <h3>{title}{count !== undefined && count !== null && <span className="count">{count}</span>}</h3>
          {sub && <span className="card-sub">{sub}</span>}
          {actions && <div className="card-actions">{actions}</div>}
        </div>
      )}
      <div className="card-body">{children}</div>
    </section>
  )
}

export function Segmented({ options, value, onChange, label, small = false }) {
  return (
    <div className={`segmented ${small ? 'small' : ''}`} role="tablist" aria-label={label}>
      {options.map((o) => (
        <button key={o.key} type="button" role="tab" aria-selected={value === o.key}
          className={value === o.key ? 'active' : ''} onClick={() => onChange(o.key)} disabled={o.disabled}>
          {o.label}{o.count !== undefined && <span className="seg-count">{o.count}</span>}
        </button>
      ))}
    </div>
  )
}

export function Disclosure({ summary, children, defaultOpen = false, className = '', forceOpen = false }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(defaultOpen)
  const shown = open || printAll || forceOpen
  return (
    <div className={`disclosure ${shown ? 'open' : ''} ${className}`}>
      <button type="button" className="disclosure-btn" aria-expanded={shown} onClick={() => setOpen(!open)}>
        <Icon name="chevron" size={14} className="rot" /><span>{summary}</span>
      </button>
      {shown && <div className="disclosure-body">{children}</div>}
    </div>
  )
}

function allowedText(v) {
  if (v && typeof v === 'object' && 'allowed' in v) {
    const rest = Object.entries(v).filter(([k, x]) => k !== 'allowed' && !isEmpty(x))
    const head = v.allowed === true ? 'Allowed' : v.allowed === false ? 'Not allowed' : str(v.allowed)
    return rest.length ? `${head} · ${rest.map(([, x]) => str(x)).join(' · ')}` : head
  }
  return null
}

/** Any extracted value, laid out by shape (text, list, object, list of objects). */
export function Value({ v, depth = 0 }) {
  if (isEmpty(v)) return <span className="muted">Not stated</span>
  if (typeof v === 'boolean') return <span>{v ? 'Yes' : 'No'}</span>
  if (typeof v === 'number') return <span className="num">{v}</span>
  if (typeof v === 'string') {
    const hint = amountHint(v)
    return <span className="value-text">{v}{hint && <span className="hint"> ≈ {hint}</span>}</span>
  }
  const allowed = allowedText(v)
  if (allowed) return <span>{allowed}</span>
  if (Array.isArray(v)) {
    const items = v.filter((x) => !isEmpty(x))
    if (items.every((x) => typeof x !== 'object')) {
      return <span className="inline-list">{items.map((x, i) => <span key={i} className="tag">{str(x)}</span>)}</span>
    }
    const objs = items.filter((x) => x && typeof x === 'object' && !Array.isArray(x))
    const cols = [...new Set(objs.flatMap((o) => Object.keys(o).filter((k) => !isEmpty(o[k]))))]
    if (depth > 1 || cols.length > 7) return <ul className="plain">{items.map((x, i) => <li key={i}><Value v={x} depth={depth + 1} /></li>)}</ul>
    return (
      <div className="table-wrap"><table className="mini">
        <thead><tr>{cols.map((c) => <th key={c}>{humanize(c)}</th>)}</tr></thead>
        <tbody>{objs.map((o, i) => <tr key={i}>{cols.map((c) => <td key={c}><Value v={o[c]} depth={depth + 1} /></td>)}</tr>)}</tbody>
      </table></div>
    )
  }
  const entries = Object.entries(v).filter(([, x]) => !isEmpty(x))
  if (depth > 2) return <span>{entries.map(([k, x]) => `${humanize(k)}: ${str(x)}`).join('; ')}</span>
  return (
    <dl className="kv-inline">
      {entries.map(([k, x]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={x} depth={depth + 1} /></dd></div>)}
    </dl>
  )
}

export function Quote({ text, label = 'Text in the tender' }) {
  if (!text) return null
  return (
    <figure className="quote">
      <figcaption>{label}</figcaption>
      <blockquote>{text}</blockquote>
    </figure>
  )
}

/** Plain-language note on how the row was located, only when something is unusual. */
export function SourceNote({ status, verification, cited }) {
  const notes = {
    found_on_other_page: 'The page was corrected to where the text is printed.',
    found_in_amendment: 'The text is printed in an amendment.',
    snapped_to_source: 'The wording was matched to the printed text.',
    not_found_in_source: 'This text could not be found in the tender documents. Check it manually.',
  }
  const parts = []
  if (notes[status]) parts.push(notes[status])
  if (verification === 'visual_source_verification_required') parts.push('It comes from a scanned page; check it visually.')
  if (cited && status === 'found_on_other_page') parts.push(`(first cited as ${cited})`)
  if (!parts.length) return null
  return <p className={`source-note ${status === 'not_found_in_source' ? 'warn' : ''}`}><Icon name="info" size={13} />{parts.join(' ')}</p>
}
