import { createContext, useContext, useState } from 'react'
import { asArray, asObject, humanize, isEmpty, reasonLabel, str, amountHint } from '../lib/format.js'
import { refLabel } from '../lib/sources.js'

export const AnalysisContext = createContext({
  jobId: null, view: null, focus: null, printAll: false, files: null,
  navigate: () => {}, openSource: () => {}, sectionHref: () => '#',
})

export const useAnalysis = () => useContext(AnalysisContext)

const PATHS = {
  chevron: 'M9 6l6 6-6 6',
  down: 'M6 9l6 6 6-6',
  search: 'M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14zM20 20l-4-4',
  file: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5',
  external: 'M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5',
  alert: 'M12 3l9.5 17h-19zM12 10v4M12 17.5v.5',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  clock: 'M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM12 7v5l3 2',
  calendar: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4',
  layers: 'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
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
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  edit: 'M4 20h4L19 9l-4-4L4 16zM14 6l4 4',
  upload: 'M12 20V9M7 14l5-5 5 5M5 4h14',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  doc: 'M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6',
  rupee: 'M7 5h10M7 9h10M7 5c6 0 6 8 0 8l7 7',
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

export function Chip({ children, tone = 'neutral', title, className = '', icon }) {
  return (
    <span className={`chip chip-${tone} ${className}`} title={title}>
      {icon && <Icon name={icon} size={12} />}
      {children}
    </span>
  )
}

export function ConfidenceMark({ confidence, compact = false }) {
  const c = asObject(confidence)
  if (!c.status || c.status === 'unknown') return <span className="conf conf-unknown" title="No confidence recorded">—</span>
  if (c.status === 'verified') {
    return (
      <span className="conf conf-ok" title="Verified against the tender's own text by code">
        <Icon name="check" size={13} />{!compact && 'Verified'}
      </span>
    )
  }
  const reasons = asArray(c.reasons).map(reasonLabel)
  return (
    <span className="conf conf-review" title={reasons.length ? `Needs review: ${reasons.join('; ')}` : 'Needs review'}>
      <Icon name="flag" size={13} />{!compact && 'Review'}
    </span>
  )
}

export function AmendedChip({ subject, by, compact = false }) {
  const { sectionHref } = useAnalysis()
  if (!subject && !by) return null
  const label = compact ? 'Amended' : by ? `Amended · ${by}` : 'Amended'
  if (!subject) return <Chip tone="amend" icon="history" title={by ? `Amended by ${by}` : 'Amended'}>{label}</Chip>
  return (
    <a className="chip chip-amend chip-link" href={sectionHref('amendments', subject)} title="Open the amendment history"
      onClick={(e) => e.stopPropagation()}>
      <Icon name="history" size={12} />{label}
    </a>
  )
}

export function SourceButton({ refs, compact = false }) {
  const { openSource } = useAnalysis()
  const list = asArray(refs).filter((r) => r && (r.file || r.page || r.label))
  if (!list.length) return <span className="muted">—</span>
  return (
    <span className="src-list">
      {list.slice(0, compact ? 2 : 6).map((r, i) => (
        <button key={i} type="button" className="src-btn" title={`Open ${refLabel(r)}`}
          onClick={(e) => { e.stopPropagation(); openSource(r) }}>
          <Icon name="file" size={12} />{refLabel(r, { short: true })}
        </button>
      ))}
      {compact && list.length > 2 && <span className="muted small">+{list.length - 2}</span>}
    </span>
  )
}

export function Empty({ children, icon = 'info' }) {
  return <div className="empty"><Icon name={icon} size={18} /><span>{children}</span></div>
}

export function SectionHead({ title, subtitle, actions, icon }) {
  return (
    <header className="section-head">
      <div>
        <h2>{icon && <Icon name={icon} size={20} />}{title}</h2>
        {subtitle && <p className="section-sub">{subtitle}</p>}
      </div>
      {actions && <div className="section-actions">{actions}</div>}
    </header>
  )
}

export function Panel({ title, children, actions, className = '', id, count }) {
  return (
    <section className={`panel ${className}`} id={id}>
      {(title || actions) && (
        <div className="panel-head">
          <h3>{title}{count !== undefined && <span className="count">{count}</span>}</h3>
          {actions}
        </div>
      )}
      <div className="panel-body">{children}</div>
    </section>
  )
}

export function Segmented({ options, value, onChange, label }) {
  return (
    <div className="segmented" role="tablist" aria-label={label}>
      {options.map((o) => (
        <button key={o.key} type="button" role="tab" aria-selected={value === o.key}
          className={value === o.key ? 'active' : ''} onClick={() => onChange(o.key)} disabled={o.disabled}>
          {o.label}{o.count !== undefined && <span className="seg-count">{o.count}</span>}
        </button>
      ))}
    </div>
  )
}

export function Disclosure({ summary, children, defaultOpen = false, className = '' }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(defaultOpen)
  const shown = open || printAll
  return (
    <div className={`disclosure ${shown ? 'open' : ''} ${className}`}>
      <button type="button" className="disclosure-btn" aria-expanded={shown} onClick={() => setOpen(!open)}>
        <Icon name="chevron" size={14} className="rot" />{summary}
      </button>
      {shown && <div className="disclosure-body">{children}</div>}
    </div>
  )
}

/** Any extracted value, laid out by shape (text, list, object, list of objects). Never JSON for the reader. */
export function Value({ v, depth = 0 }) {
  if (isEmpty(v)) return <span className="muted">Not stated</span>
  if (typeof v === 'boolean') return <span>{v ? 'Yes' : 'No'}</span>
  if (typeof v === 'number') return <span className="num">{v}</span>
  if (typeof v === 'string') {
    const hint = amountHint(v)
    return <span className="value-text">{v}{hint && <span className="hint"> ≈ {hint}</span>}</span>
  }
  if (Array.isArray(v)) {
    const items = v.filter((x) => !isEmpty(x))
    if (items.every((x) => typeof x !== 'object')) {
      return items.length <= 12 ? <span className="inline-list">{items.map((x, i) => <span key={i} className="tag">{str(x)}</span>)}</span>
        : <span>{items.map(str).join(', ')}</span>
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

export function ReasonList({ reasons }) {
  const list = asArray(reasons)
  if (!list.length) return null
  return <ul className="reasons">{list.map((r) => <li key={r}><Icon name="flag" size={12} />{reasonLabel(r)}</li>)}</ul>
}

export function Quote({ text, byModel }) {
  if (!text) return null
  return (
    <figure className="quote">
      <blockquote>{text}</blockquote>
      {byModel && byModel !== text && <figcaption>Model's wording: “{byModel}”</figcaption>}
    </figure>
  )
}

export function EvidenceLine({ status, verification, cited }) {
  const labels = {
    found_on_cited_page: 'Found word for word on the cited page', found: 'Found word for word',
    found_on_other_page: 'Found word for word; page corrected', found_in_amendment: 'Found in the amendment text',
    snapped_to_source: 'Aligned to the page text', not_found_in_source: 'Not found in the source — check manually',
  }
  if (!status && !verification) return null
  return (
    <p className="evidence-line">
      <Icon name={status === 'not_found_in_source' ? 'alert' : 'shield'} size={13} />
      {labels[status] || humanize(status || '')}
      {verification === 'visual_source_verification_required' && ' · from a scanned page: check visually'}
      {cited && ` · model cited ${cited}`}
    </p>
  )
}
