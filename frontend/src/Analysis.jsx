import { useCallback, useEffect, useMemo, useState } from 'react'
import Shell from './Shell.jsx'
import { buildView } from './lib/adapter.js'
import {
  computeReadiness, getEvaluator, saveCriterion, saveDecision, saveScore, saveStage, setEvaluator, stageBadge,
} from './lib/desk.js'
import { countdown, fmtNum } from './lib/format.js'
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
  { key: 'overview', label: 'Overview', short: 'Overview', icon: 'grid', Component: Overview },
  { key: 'dates', label: 'Dates & fees', short: 'Dates', icon: 'calendar', Component: Dates },
  { key: 'eligibility', label: 'Eligibility', short: 'Eligibility', icon: 'shield', Component: Eligibility },
  { key: 'technical', label: 'Technical scoring', short: 'Technical', icon: 'scale', Component: Technical },
  { key: 'amendments', label: 'Amendments', short: 'Changes', icon: 'history', Component: Amendments },
  { key: 'conditions', label: 'Other conditions', short: 'Conditions', icon: 'list', Component: Conditions },
  { key: 'review', label: 'Review items', short: 'Review', icon: 'flag', Component: Review },
  { key: 'reports', label: 'Reports & exports', short: 'Reports', icon: 'download', Component: Reports },
  { key: 'decision', label: 'Bid decision', short: 'Decision', icon: 'gavel', Component: Decision },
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
  jobId, job, rubric, desk: deskProp = null, onDeskChange, onResume,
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

  // Build left-rail navigation groups (all sections stay visible vertically at every laptop width)
  const el = view.eligibility
  const t = view.technical
  const am = view.amendments
  const bidCount = el.stageCounts.bid || 0
  const otherCount = el.rows.filter((r) => r.stage !== 'bid').length
  const tqWarn = t.totals.totalMismatch || t.totals.mismatches.length > 0
  const badge = stageBadge(desk)
  const deadline = view.dates.find((d) => d.key === 'final_submission_date')
  const cd = deadline?.value ? countdown(deadline.value) : null
  const emd = view.fees.find((f) => f.key === 'emd_amount')

  const openTender = [
    ['Stage', badge.label, badge.tone],
    ['Deadline', cd ? cd.text : (deadline?.value || 'Not stated'), cd?.tone || ''],
    ['EMD', emd?.hint || emd?.value || 'Not stated', ''],
    ['Method', view.overview.methodLine || view.method.type || 'Not stated', ''],
  ]

  const decisionBadge = desk?.decision?.value === 'bid'
    ? { badge: 'Bid', badgeTone: 'ok' }
    : desk?.decision?.value === 'no_bid'
      ? { badge: 'No-bid', badgeTone: 'bad' }
      : readiness.blockers.length > 0
        ? { badge: `${readiness.blockers.length} blocker${readiness.blockers.length === 1 ? '' : 's'}`, badgeTone: 'warn' }
        : {}

  const groups = [
    {
      label: 'Pipeline',
      items: [{ key: 'home', label: 'All tenders', short: 'Pipeline', icon: 'left', href: '#/' }],
    },
    {
      label: 'Tender analysis',
      items: [
        { key: 'overview', label: 'Overview', short: 'Overview', icon: 'grid', href: sectionHref('overview'), active: current.key === 'overview' },
        {
          key: 'dates', label: 'Dates & fees', short: 'Dates', icon: 'calendar', href: sectionHref('dates'),
          active: current.key === 'dates',
          badge: view.dates.filter((d) => d.value || d.original).length + view.fees.length,
          dot: view.dates.some((d) => d.warning) ? 'warn' : view.dates.some((d) => d.amended) ? 'amend' : null,
        },
        {
          key: 'eligibility', label: 'Eligibility', short: 'Eligibility', icon: 'shield', href: sectionHref('eligibility'),
          active: current.key === 'eligibility',
          badge: readiness.eligibility.checked > 0 ? `${readiness.eligibility.checked}/${bidCount}` : bidCount,
          badgeTone: readiness.eligibility.notMet > 0 ? 'bad' : readiness.eligibility.needDoc > 0 ? 'warn' : readiness.eligibility.meets === bidCount && bidCount > 0 ? 'ok' : 'muted',
          dot: el.rows.some((r) => r.stage === 'bid' && (r.subject || r.amendedBy)) ? 'amend' : null,
        },
        {
          key: 'technical', label: 'Technical', short: 'Technical', icon: 'scale', href: sectionHref('technical'),
          active: current.key === 'technical',
          badge: t.rows ? `${fmtNum(t.totals.computed)}m` : 'None',
          badgeTone: tqWarn ? 'warn' : 'muted',
          dim: !t.rows,
        },
        {
          key: 'amendments', label: 'Amendments', short: 'Changes', icon: 'history', href: sectionHref('amendments'),
          active: current.key === 'amendments',
          badge: am.changes.length,
          badgeTone: am.changes.length > 0 ? 'amend' : 'muted',
          dim: am.changes.length === 0 && am.docs.length === 0,
        },
        {
          key: 'conditions', label: 'Other conditions', short: 'Conditions', icon: 'list', href: sectionHref('conditions'),
          active: current.key === 'conditions',
          badge: otherCount,
          dim: otherCount === 0 && view.contract.length === 0,
        },
        {
          key: 'review', label: 'Review items', short: 'Review', icon: 'flag', href: sectionHref('review'),
          active: current.key === 'review',
          badge: view.review.count,
          badgeTone: view.review.count > 0 ? 'warn' : 'ok',
        },
        {
          key: 'reports', label: 'Reports & exports', short: 'Reports', icon: 'download', href: sectionHref('reports'),
          active: current.key === 'reports',
        },
      ],
    },
    {
      label: 'Bid desk',
      items: [
        {
          key: 'decision', label: 'Bid decision', short: 'Decision', icon: 'gavel', href: sectionHref('decision'),
          active: current.key === 'decision',
          ...decisionBadge,
        },
      ],
    },
  ]

  const eyebrow = (
    <>
      <span>{current.label}</span>
      {view.overview.authority && <><span>·</span><span>{view.overview.authority}</span></>}
      {view.overview.reference && <><span>·</span><span className="mono">Ref. {view.overview.reference}</span></>}
      {!view.complete && <Chip tone="bad" icon="alert">Incomplete</Chip>}
    </>
  )

  const headerRight = (
    <>
      <EvaluatorPill name={evaluator} onChange={setEvaluatorState} />
      <a href={sectionHref('decision')} style={{ textDecoration: 'none' }}>
        <Chip tone={badge.tone} title="Go to Bid / No-bid decision">{badge.label}</Chip>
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
      <Shell groups={groups} openTender={openTender} eyebrow={eyebrow} title={view.shortTitle} headerRight={headerRight}>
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
