import { useCallback, useEffect, useMemo, useState } from 'react'
import Shell from './Shell.jsx'
import { buildView } from './lib/adapter.js'
import {
  computeReadiness, getEvaluator, saveCriterion, saveDecision, saveScore, saveStage, setEvaluator, stageBadge,
} from './lib/desk.js'
import { fmtNum } from './lib/format.js'
import { buildAppNav } from './lib/nav.js'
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
import Decision from './sections/Decision.jsx'

export const SECTIONS = [
  { key: 'overview', label: 'Overview', icon: 'grid', Component: Overview },
  { key: 'dates', label: 'Dates & fees', icon: 'calendar', Component: Dates },
  { key: 'eligibility', label: 'Eligibility', icon: 'shield', Component: Eligibility },
  { key: 'technical', label: 'Technical', icon: 'scale', Component: Technical },
  { key: 'amendments', label: 'Amendments', icon: 'history', Component: Amendments },
  { key: 'conditions', label: 'Conditions', title: 'Other conditions & contract terms', icon: 'list', Component: Conditions },
  { key: 'review', label: 'Review', title: 'Review items & ambiguities', icon: 'flag', Component: Review },
  { key: 'reports', label: 'Reports', title: 'Reports & exports', icon: 'download', Component: Reports },
  { key: 'decision', label: 'Bid decision', title: 'Bid / No-bid decision & audit log', icon: 'gavel', Component: Decision },
]

function EvaluatorPill({ name, onChange }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(name)
  const initials = name.split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase() || 'BT'
  const commit = () => {
    const clean = setEvaluator(draft)
    onChange(clean)
    setDraft(clean)
    setEditing(false)
  }
  if (editing) {
    return (
      <form className="eval-input-inline" onSubmit={(e) => { e.preventDefault(); commit() }}>
        <input
          type="text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          autoFocus
          maxLength={60}
          aria-label="Your name for saved checks"
          placeholder="Your name"
        />
        <button type="submit" className="icon-btn" style={{ width: 22, height: 22 }} aria-label="Save name">
          <Icon name="check" size={13} />
        </button>
      </form>
    )
  }
  return (
    <button
      type="button"
      className="eval-chip"
      onClick={() => { setDraft(name); setEditing(true) }}
      title="Evaluator name recorded on checks and decisions (click to change)"
    >
      <span className="eval-avatar">{initials}</span>
      <span>{name}</span>
    </button>
  )
}

export default function Analysis({
  jobId, job, jobsList = null, rubric, desk: deskProp = null, onDeskChange, onResume,
  section = 'overview', focus = null, printAll = false, files: filesProp,
}) {
  const view = useMemo(() => buildView(rubric, job), [rubric, job])
  const [files, setFiles] = useState(filesProp ?? null)
  const [source, setSource] = useState(null)
  const [localDesk, setLocalDesk] = useState(deskProp)
  const [evaluator, setEvaluatorState] = useState(getEvaluator)

  useEffect(() => { setLocalDesk(deskProp) }, [deskProp])
  const desk = onDeskChange ? deskProp : localDesk
  const updateDeskState = useCallback((next) => {
    if (onDeskChange) onDeskChange(next)
    else setLocalDesk(next)
  }, [onDeskChange])

  useEffect(() => {
    if (filesProp !== undefined || !jobId) return
    fetch(`/api/jobs/${jobId}/files`).then((r) => (r.ok ? r.json() : { files: [] })).then(setFiles).catch(() => setFiles({ files: [] }))
  }, [jobId, filesProp])

  const current = SECTIONS.find((s) => s.key === section) || SECTIONS[0]
  useEffect(() => { if (!focus && !printAll) window.scrollTo?.({ top: 0 }) }, [section, focus, printAll])

  const sectionHref = useCallback((s, f) => href(['jobs', jobId, s], f ? { focus: f } : undefined), [jobId])
  const readiness = useMemo(() => computeReadiness(view, desk), [view, desk])

  const deskActions = useMemo(() => {
    if (!jobId) return null
    return {
      async updateCriterion(criterionId, status, note = '') {
        const next = await saveCriterion(jobId, { criterion_id: criterionId, status, note, evaluator })
        updateDeskState(next)
        return next
      },
      async updateScore(criterionId, marks, note = '') {
        const next = await saveScore(jobId, { criterion_id: criterionId, marks, note, evaluator })
        updateDeskState(next)
        return next
      },
      async submitDecision(decision, reason) {
        const next = await saveDecision(jobId, { decision, reason, evaluator })
        updateDeskState(next)
        return next
      },
      async updateStage(stage, { result = null, note = '' } = {}) {
        const next = await saveStage(jobId, { stage, result, note, evaluator })
        updateDeskState(next)
        return next
      },
    }
  }, [jobId, evaluator, updateDeskState])

  const ctx = useMemo(() => ({
    jobId, job, view, desk, readiness, evaluator, setEvaluatorName: (n) => setEvaluatorState(setEvaluator(n)),
    focus, printAll, files, sectionHref, deskActions,
    navigate: (s, f) => go(['jobs', jobId, s], f ? { focus: f } : undefined),
    openSource: (ref) => setSource(ref),
  }), [jobId, job, view, desk, readiness, evaluator, focus, printAll, files, sectionHref, deskActions])

  // Sidebar stays strictly for overall pipeline & tender-list navigation (no per-tender section links)
  const groups = useMemo(() => buildAppNav(jobsList, { activeJobId: jobId }), [jobsList, jobId])

  // Print-all view (also used by completeness.test.jsx across all 36 rubrics)
  if (printAll) {
    const printSections = SECTIONS.filter((s) => s.key !== 'decision')
    return (
      <AnalysisContext.Provider value={ctx}>
        <div className="print-root analysis print-all">
          <div className="hero-card" style={{ marginBottom: 18 }}>
            <h1 className="hero-title">{view.title}</h1>
            <p className="hero-meta">
              {[view.overview.authority, view.overview.reference && `Ref. ${view.overview.reference}`, view.overview.location].filter(Boolean).join(' · ')}
            </p>
          </div>
          <div className="print-sections">
            {printSections.map(({ key, Component }) => (
              <div key={key} className="print-section" data-section={key}><Component /></div>
            ))}
          </div>
        </div>
      </AnalysisContext.Provider>
    )
  }

  // Horizontal section tabs at the top of the tender content area
  const el = view.eligibility
  const t = view.technical
  const am = view.amendments
  const bidCount = el.stageCounts.bid || 0
  const otherCount = el.rows.filter((r) => r.stage !== 'bid').length
  const tqWarn = t.totals.totalMismatch || t.totals.mismatches.length > 0
  const badge = stageBadge(desk)

  const decisionBadge = desk?.decision?.value === 'bid'
    ? { badge: 'Bid', badgeTone: 'ok' }
    : desk?.decision?.value === 'no_bid'
      ? { badge: 'No-bid', badgeTone: 'bad' }
      : readiness.blockers.length > 0
        ? { badge: readiness.blockers.length, badgeTone: 'warn' }
        : {}

  const tabs = [
    { key: 'overview', label: 'Overview', icon: 'grid' },
    {
      key: 'dates', label: 'Dates & fees', icon: 'calendar',
      badge: view.dates.filter((d) => d.value || d.original).length + view.fees.length,
      dot: view.dates.some((d) => d.warning) ? 'warn' : view.dates.some((d) => d.amended) ? 'amend' : null,
    },
    {
      key: 'eligibility', label: 'Eligibility', icon: 'shield',
      badge: readiness.eligibility.checked > 0 ? `${readiness.eligibility.checked}/${bidCount}` : bidCount,
      badgeTone: readiness.eligibility.notMet > 0 ? 'bad' : readiness.eligibility.needDoc > 0 ? 'warn' : readiness.eligibility.meets === bidCount && bidCount > 0 ? 'ok' : 'muted',
      dot: el.rows.some((r) => r.stage === 'bid' && (r.subject || r.amendedBy)) ? 'amend' : null,
    },
    {
      key: 'technical', label: 'Technical', icon: 'scale',
      badge: t.rows ? `${fmtNum(t.totals.computed)}m` : null,
      badgeTone: tqWarn ? 'warn' : 'muted',
      dim: !t.rows,
    },
    {
      key: 'amendments', label: 'Amendments', icon: 'history',
      badge: am.changes.length,
      badgeTone: am.changes.length > 0 ? 'amend' : 'muted',
      dim: am.changes.length === 0 && am.docs.length === 0,
    },
    {
      key: 'conditions', label: 'Conditions', title: 'Other conditions & contract terms', icon: 'list',
      badge: otherCount,
      dim: otherCount === 0 && view.contract.length === 0,
    },
    {
      key: 'review', label: 'Review', title: 'Review items & ambiguities', icon: 'flag',
      badge: view.review.count,
      badgeTone: view.review.count > 0 ? 'warn' : 'ok',
    },
    { key: 'reports', label: 'Reports', title: 'Reports & exports', icon: 'download' },
    {
      key: 'decision', label: 'Bid decision', title: 'Bid / No-bid decision & audit log', icon: 'gavel',
      ...decisionBadge,
    },
  ]

  const subHeader = (
    <nav className="section-tabs" aria-label="Tender sections">
      {tabs.map((tab) => {
        const active = current.key === tab.key
        return (
          <a
            key={tab.key}
            href={sectionHref(tab.key)}
            className={`stab ${active ? 'active' : ''} ${tab.dim ? 'is-dim' : ''}`}
            aria-current={active ? 'page' : undefined}
            title={tab.title || tab.label}
          >
            <span>{tab.label}</span>
            {tab.badge !== undefined && tab.badge !== null && tab.badge !== '' && (
              <span className={`stab-badge tone-${tab.badgeTone || 'muted'}`}>{tab.badge}</span>
            )}
            {tab.dot && <span className={`stab-dot tone-${tab.dot}`} />}
          </a>
        )
      })}
    </nav>
  )

  const eyebrow = (
    <>
      {view.overview.authority && <span>{view.overview.authority}</span>}
      {view.overview.reference && <><span>·</span><span className="mono">Ref. {view.overview.reference}</span></>}
      {view.overview.methodLine && <Chip tone="info">{view.overview.methodLine}</Chip>}
      {!view.complete && <Chip tone="bad" icon="alert">Incomplete</Chip>}
    </>
  )

  const headerRight = (
    <>
      <EvaluatorPill name={evaluator} onChange={setEvaluatorState} />
      <a href={sectionHref('decision')} style={{ textDecoration: 'none' }}>
        <Chip tone={badge.tone} title="Go to Bid decision">{badge.label}</Chip>
      </a>
      {job?.report_available && (
        <a className="btn small" href={`/api/jobs/${jobId}/report.pdf`}>
          <Icon name="download" size={13} />Report PDF
        </a>
      )}
      <a className="btn small ghost" href={href(['jobs', jobId, 'print'])} target="_blank" rel="noreferrer">
        <Icon name="printer" size={13} />Print
      </a>
    </>
  )

  return (
    <AnalysisContext.Provider value={ctx}>
      <Shell
        groups={groups}
        eyebrow={eyebrow}
        title={view.shortTitle}
        headerRight={headerRight}
        subHeader={subHeader}
      >
        {!view.complete && view.completenessProblem && (
          <div className="banner bad">
            <Icon name="alert" size={16} />
            <span style={{ flex: 1 }}>
              <strong>Incomplete extraction:</strong> {view.completenessProblem}. Check the extracted items against the source tender before relying on them; report downloads are held until complete.
            </span>
            {onResume && <button type="button" className="btn small" onClick={onResume}>Run again</button>}
          </div>
        )}
        <main className="analysis-main" key={current.key}>
          <current.Component />
        </main>
        {source && (
          <SourceViewer
            jobId={jobId}
            files={files}
            source={source}
            baseFiles={view.documents.base}
            docs={view.docs}
            onClose={() => setSource(null)}
          />
        )}
      </Shell>
    </AnalysisContext.Provider>
  )
}
