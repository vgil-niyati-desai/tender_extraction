import { useCallback, useEffect, useMemo, useState } from 'react'
import { buildView } from './lib/adapter.js'
import { fmtNum } from './lib/format.js'
import { go, href } from './lib/router.js'
import { AnalysisContext, Chip, Icon } from './components/ui.jsx'
import SourceViewer from './components/SourceViewer.jsx'
import Overview from './sections/Overview.jsx'
import Dates from './sections/Dates.jsx'
import Eligibility from './sections/Eligibility.jsx'
import Technical from './sections/Technical.jsx'
import Amendments from './sections/Amendments.jsx'
import Conditions from './sections/Conditions.jsx'
import Review from './sections/Review.jsx'
import Reports from './sections/Reports.jsx'

export const SECTIONS = [
  { key: 'overview', label: 'Overview', icon: 'grid', Component: Overview },
  { key: 'dates', label: 'Key dates & fees', icon: 'calendar', Component: Dates },
  { key: 'eligibility', label: 'Eligibility', icon: 'shield', Component: Eligibility },
  { key: 'technical', label: 'Technical evaluation', icon: 'scale', Component: Technical },
  { key: 'amendments', label: 'Amendments', icon: 'history', Component: Amendments },
  { key: 'conditions', label: 'Other conditions', icon: 'list', Component: Conditions },
  { key: 'review', label: 'Review items', icon: 'flag', Component: Review },
  { key: 'reports', label: 'Reports & downloads', icon: 'download', Component: Reports },
]

function navMeta(view) {
  const t = view.technical
  const am = view.amendments
  const el = view.eligibility
  const reviewIn = (section) => view.review.items.filter((i) => i.section === section).length
  return {
    overview: {},
    dates: { count: view.dates.filter((d) => d.value || d.original).length + view.fees.length, amended: view.dates.some((d) => d.amended || d.subject) || view.fees.some((f) => f.subject),
      review: reviewIn('tender_details') },
    eligibility: { count: el.stageCounts.bid || 0, amended: el.rows.some((r) => r.stage === 'bid' && (r.subject || r.amendedBy)),
      review: el.rows.filter((r) => r.stage === 'bid' && r.confidence.status === 'review').length },
    technical: { count: t.rows ? `${fmtNum(t.totals.computed)}` : '—', amended: Object.keys(am.byRow).some((id) => am.subjects.find((s) => s.rowId === id)?.rowKind === 'tq'),
      review: reviewIn('technical'), warn: t.totals.totalMismatch || t.totals.mismatches.length > 0 },
    amendments: { count: am.changes.length, review: reviewIn('amendments') },
    conditions: { count: el.rows.filter((r) => r.stage !== 'bid').length,
      review: el.rows.filter((r) => r.stage !== 'bid' && r.confidence.status === 'review').length },
    review: { count: view.review.count, warnPlain: view.review.count > 0 },
    reports: {},
  }
}

function Sidebar({ jobId, section, meta }) {
  return (
    <nav className="sidebar" aria-label="Analysis sections">
      <ul>
        {SECTIONS.map((s) => {
          const m = meta[s.key] || {}
          return (
            <li key={s.key}>
              <a href={href(['jobs', jobId, s.key])} className={section === s.key ? 'active' : ''} aria-current={section === s.key ? 'page' : undefined}>
                <Icon name={s.icon} size={16} />
                <span className="nav-label">{s.label}</span>
                <span className="nav-badges">
                  {m.amended && <span className="dot dot-amend" title="Contains amended values" />}
                  {m.review > 0 && <span className="dot dot-review" title={`${m.review} to review`} />}
                  {m.warn && <Icon name="alert" size={13} className="warn-text" title="Marks do not add up" />}
                  {m.count !== undefined && <span className={`nav-count ${m.warnPlain ? 'warn' : ''}`}>{m.count}</span>}
                </span>
              </a>
            </li>
          )
        })}
      </ul>
      <div className="nav-legend small muted">
        <span><span className="dot dot-amend" /> amended</span>
        <span><span className="dot dot-review" /> to review</span>
      </div>
    </nav>
  )
}

function Header({ view, job, jobId, printAll }) {
  const am = view.amendments
  return (
    <header className="tender-head">
      <div className="th-main">
        {!printAll && <a className="crumb" href="#/"><Icon name="home" size={13} />All tenders</a>}
        <h1 title={view.title}>{view.title}</h1>
        <p className="th-sub">
          {[view.overview.authority, view.overview.reference && `Ref. ${view.overview.reference}`, view.overview.location].filter(Boolean).join(' · ')}
        </p>
        <div className="th-chips">
          {view.overview.methodLine && <Chip tone="accent">{view.overview.methodLine}</Chip>}
          {job?.status === 'complete' ? <Chip tone="ok" icon="check">Complete</Chip> : <Chip tone="danger" icon="alert" title={view.completenessProblem}>Incomplete</Chip>}
          {am.docs.length > 0 && <Chip tone="amend" icon="history">{am.docs.length} amendment {am.docs.length === 1 ? 'document' : 'documents'}</Chip>}
          {view.review.count > 0 && <Chip tone="warn" icon="flag">{view.review.count} to review</Chip>}
          {job?.imported && <Chip tone="muted" title={job.label}>Imported rubric</Chip>}
        </div>
      </div>
      {!printAll && (
        <div className="th-actions">
          {job?.report_available && <a className="btn" href={`/api/jobs/${jobId}/report.pdf`}><Icon name="download" size={14} />Report PDF</a>}
          <a className="btn ghost" href={href(['jobs', jobId, 'print'])} target="_blank" rel="noreferrer"><Icon name="printer" size={14} />Print</a>
        </div>
      )}
      {!view.complete && view.completenessProblem && (
        <p className="incomplete-banner"><Icon name="alert" size={14} />INCOMPLETE: {view.completenessProblem}. Check the analysis against the tender before relying on it; downloads are blocked.</p>
      )}
    </header>
  )
}

export default function Analysis({ jobId, job, rubric, section = 'overview', focus = null, printAll = false, files: filesProp }) {
  const view = useMemo(() => buildView(rubric, job), [rubric, job])
  const [files, setFiles] = useState(filesProp ?? null)
  const [source, setSource] = useState(null)
  useEffect(() => {
    if (filesProp !== undefined || !jobId) return
    fetch(`/api/jobs/${jobId}/files`).then((r) => (r.ok ? r.json() : { files: [] })).then(setFiles).catch(() => setFiles({ files: [] }))
  }, [jobId, filesProp])
  const current = SECTIONS.find((s) => s.key === section) || SECTIONS[0]
  useEffect(() => { if (!focus && !printAll) window.scrollTo?.({ top: 0 }) }, [section, focus, printAll])
  const sectionHref = useCallback((s, f) => href(['jobs', jobId, s], f ? { focus: f } : undefined), [jobId])
  const ctx = useMemo(() => ({
    jobId, job, view, focus, printAll, files, sectionHref,
    navigate: (s, f) => go(['jobs', jobId, s], f ? { focus: f } : undefined),
    openSource: (ref) => setSource(ref),
  }), [jobId, job, view, focus, printAll, files, sectionHref])
  const meta = useMemo(() => navMeta(view), [view])

  return (
    <AnalysisContext.Provider value={ctx}>
      <div className={`analysis ${printAll ? 'print-all' : ''}`}>
        <Header view={view} job={job} jobId={jobId} printAll={printAll} />
        {printAll ? (
          <div className="print-sections">
            {SECTIONS.map(({ key, Component }) => <div key={key} className="print-section" data-section={key}><Component /></div>)}
          </div>
        ) : (
          <div className="analysis-body">
            <Sidebar jobId={jobId} section={current.key} meta={meta} />
            <main className="analysis-main" key={current.key}><current.Component /></main>
          </div>
        )}
        {source && <SourceViewer jobId={jobId} files={files} source={source} baseFiles={view.documents.base} onClose={() => setSource(null)} />}
      </div>
    </AnalysisContext.Provider>
  )
}
