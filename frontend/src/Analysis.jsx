import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Shell from './Shell.jsx'
import { buildView } from './lib/adapter.js'
import { fetchDisplay } from './lib/display.js'
import {
  computeReadiness, getEvaluator, saveCriterion, saveDecision, saveScore, saveStage, setEvaluator, stageBadge,
} from './lib/desk.js'
import { buildAppNav } from './lib/nav.js'
import { go, href } from './lib/router.js'
import { AnalysisContext, Chip, Icon } from './components/ui.jsx'
import SourceViewer from './components/SourceViewer.jsx'
import NextStep from './components/NextStep.jsx'
import Overview from './sections/Overview.jsx'
import Dates from './sections/Dates.jsx'
import Eligibility from './sections/Eligibility.jsx'
import Technical from './sections/Technical.jsx'
import Amendments from './sections/Amendments.jsx'
import Conditions from './sections/Conditions.jsx'
import Documents from './sections/Documents.jsx'
import Decision from './sections/Decision.jsx'

// Decision-flow order: what is it → when/how much → can we qualify → how it is marked → what changed →
// how to submit → files & open points → decide. `short` replaces the label when the tab bar is narrow;
// `shortEarly` swaps it one tier sooner (the long "Submission & other conditions" label).
export const SECTIONS = [
  { key: 'overview', label: 'Overview', Component: Overview },
  { key: 'dates', label: 'Dates & fees', short: 'Dates', title: 'Dates, fees & submission', next: 'Deadlines, EMD and fees', Component: Dates },
  { key: 'eligibility', label: 'Eligibility', next: 'Can we qualify on each bid-stage requirement?', Component: Eligibility },
  { key: 'technical', label: 'Technical', next: 'How the technical bid is marked', Component: Technical },
  { key: 'amendments', label: 'Amendments', next: 'What the corrigenda and pre-bid replies changed', Component: Amendments },
  { key: 'conditions', label: 'Submission & other conditions', short: 'Conditions', shortEarly: true, title: 'Submission requirements, other conditions & contract terms', next: 'How to submit, and the contract terms', Component: Conditions },
  { key: 'documents', label: 'Documents', title: 'Documents, points to check & reports', next: 'Tender files and points to check', Component: Documents },
  { key: 'decision', label: 'Bid decision', short: 'Decision', title: 'Bid / No-bid decision & audit log', next: 'Record bid or no-bid, with the reason', Component: Decision },
]

// Old route keys from the previous 9-tab layout land on the tab that now holds their content.
const SECTION_ALIASES = { review: 'documents', reports: 'documents' }
const resolveSection = (key) => SECTION_ALIASES[key] || key

/** "Recorded as: Bid team": the name saved on every check, score and decision. Click to change it. */
function EvaluatorPill({ name, onChange }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(name)
  const commit = () => {
    const clean = setEvaluator(draft)
    onChange(clean)
    setDraft(clean)
    setEditing(false)
  }
  const shown = name.trim().toLowerCase() === 'bid team' ? 'Bid team' : name
  if (editing) {
    return (
      <form className="eval-input-inline recorded-as-edit" onSubmit={(e) => { e.preventDefault(); commit() }}>
        <span className="recorded-as-label">Recorded as</span>
        <input
          type="text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => { if (e.key === 'Escape') { setDraft(name); setEditing(false) } }}
          autoFocus
          maxLength={60}
          aria-label="Name recorded on checks and decisions"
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
      className="recorded-as"
      onClick={() => { setDraft(name); setEditing(true) }}
      title="This name is saved on every check, score and decision. Click to change it."
    >
      <Icon name="user" size={14} />
      <span className="recorded-as-label">Recorded as:</span>
      <span className="recorded-as-name">{shown}</span>
    </button>
  )
}

/** Secondary header actions (print view) behind one small menu button. */
function MoreMenu({ items }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => { if (!ref.current?.contains(e.target)) setOpen(false) }
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey) }
  }, [open])
  return (
    <div className="more-menu" ref={ref}>
      <button
        type="button"
        className="btn small ghost more-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        More<Icon name="down" size={14} />
      </button>
      {open && (
        <div className="more-pop" role="menu">
          {items.map((it) => (
            <a key={it.key} role="menuitem" className="more-item" href={it.href} target={it.target} rel={it.target ? 'noreferrer' : undefined} onClick={() => setOpen(false)}>
              <Icon name={it.icon} size={15} />
              <span className="more-item-text">
                <span>{it.label}</span>
                {it.sub && <span className="more-item-sub">{it.sub}</span>}
              </span>
            </a>
          ))}
        </div>
      )}
    </div>
  )
}

export default function Analysis({
  jobId, job, jobsList = null, rubric, desk: deskProp = null, onDeskChange, onResume: _onResume,
  section = 'overview', focus = null, printAll = false, files: filesProp, display: displayProp,
}) {
  const view = useMemo(() => buildView(rubric, job), [rubric, job])
  const [files, setFiles] = useState(filesProp ?? null)
  // LLMThing-written display text (display.json); null until loaded or when absent — accessors fall back
  const [display, setDisplay] = useState(displayProp ?? null)
  useEffect(() => {
    if (displayProp !== undefined || !jobId || printAll) return undefined
    let live = true
    fetchDisplay(jobId).then((d) => { if (live) setDisplay(d) })
    return () => { live = false }
  }, [jobId, displayProp, printAll])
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

  const current = SECTIONS.find((s) => s.key === resolveSection(section)) || SECTIONS[0]
  useEffect(() => { if (!focus && !printAll) window.scrollTo?.({ top: 0 }) }, [section, focus, printAll])

  const sectionHref = useCallback((s, f) => href(['jobs', jobId, resolveSection(s)], f ? { focus: f } : undefined), [jobId])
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
    focus, printAll, files, sectionHref, deskActions, display,
    navigate: (s, f) => go(['jobs', jobId, resolveSection(s)], f ? { focus: f } : undefined),
    openSource: (ref) => setSource(ref),
  }), [jobId, job, view, desk, readiness, evaluator, focus, printAll, files, sectionHref, deskActions, display])

  // Sidebar stays strictly for overall pipeline & tender-list navigation (no per-tender section links)
  const groups = useMemo(() => buildAppNav(jobsList, { activeJobId: jobId }), [jobsList, jobId])

  // Print-all view (also used by completeness.test.jsx across all 36 rubrics)
  if (printAll) {
    // Every section except the decision, each exactly once (..., Documents = legend + Review + Reports)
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

  // Horizontal section tabs: plain text, counts only where they help (Eligibility, Amendments)
  const bidCount = view.eligibility.stageCounts.bid || 0
  const changeCount = view.amendments.changes.length
  const badge = stageBadge(desk)
  const counts = {
    eligibility: bidCount > 0
      ? (readiness.eligibility.checked > 0 ? `${readiness.eligibility.checked}/${bidCount}` : bidCount)
      : null,
    amendments: changeCount > 0 ? changeCount : null,
  }

  const subHeader = (
    <nav className="section-tabs" aria-label="Tender sections">
      {SECTIONS.map((tab) => {
        const active = current.key === tab.key
        const count = counts[tab.key]
        return (
          <a
            key={tab.key}
            href={sectionHref(tab.key)}
            className={`stab ${active ? 'active' : ''}`}
            aria-current={active ? 'page' : undefined}
            title={tab.title || tab.label}
          >
            <span className="stab-full">{tab.label}</span>
            {tab.short && <span className={`stab-short ${tab.shortEarly ? 'is-early' : ''}`} aria-hidden="true">{tab.short}</span>}
            {count !== null && count !== undefined && <span className="stab-badge">{count}</span>}
          </a>
        )
      })}
    </nav>
  )

  const currentIndex = SECTIONS.findIndex((s) => s.key === current.key)
  const nextSection = current.key !== 'decision' ? SECTIONS[currentIndex + 1] || null : null

  const eyebrowParts = [view.overview.authority, view.overview.methodLine].filter(Boolean)
  const eyebrow = eyebrowParts.length > 0 ? (
    <>
      {view.overview.authority && <span title={view.overview.authority}>{view.overview.authority}</span>}
      {view.overview.authority && view.overview.methodLine && <span className="eyebrow-sep">·</span>}
      {view.overview.methodLine && <span className="eyebrow-keep">{view.overview.methodLine}</span>}
    </>
  ) : null

  const headerRight = (
    <>
      <a href={sectionHref('decision')} className="stage-link" title="Bid stage: go to Bid decision">
        <Chip tone={badge.tone}>{badge.label}</Chip>
      </a>
      <EvaluatorPill name={evaluator} onChange={setEvaluatorState} />
      {job?.report_available && (
        <a className="btn small" href={`/api/jobs/${jobId}/report.pdf`}>
          <Icon name="download" size={14} />Report PDF
        </a>
      )}
      <MoreMenu
        items={[
          { key: 'print', icon: 'printer', label: 'Print view', sub: 'All sections, rows expanded', href: href(['jobs', jobId, 'print']), target: '_blank' },
          { key: 'json', icon: 'download', label: 'Download data (JSON)', sub: 'Everything extracted, as one file', href: `/api/jobs/${jobId}/rubric.json` },
          { key: 'documents', icon: 'doc', label: 'All downloads', sub: 'CSV files and tender documents', href: sectionHref('documents') },
        ]}
      />
    </>
  )

  return (
    <AnalysisContext.Provider value={ctx}>
      <Shell
        compactBelow={1200}
        stackedHeader
        groups={groups}
        eyebrow={eyebrow}
        title={view.title}
        titleTooltip={view.title}
        headerRight={headerRight}
        subHeader={subHeader}
      >
        <main className="analysis-main" key={current.key}>
          <current.Component />
          {nextSection && <NextStep label={nextSection.label} hint={nextSection.next} href={sectionHref(nextSection.key)} />}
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
