import { useEffect, useMemo, useState } from 'react'
import { CRITERION_STATUSES, criterionStatusMeta, formatTimestamp } from '../lib/desk.js'
import { CATEGORY_GROUPS, humanize, reasonLabel, stageLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import { EvidenceDetail, EvidenceTag } from './EvidenceCheck.jsx'
import { placePoints } from '../lib/bid.js'
import { pqText } from '../lib/display.js'
import {
  AmendedChip, Disclosure, Empty, Icon, Quote, SourceChips, SourceNote, useAnalysis, Value,
} from '../components/ui.jsx'

/** Status labels shown on the row pill (bidder's own check). */
const PILL_LABEL = { meets: 'Meets', not_met: "Doesn't meet", need_doc: 'Need a document', not_checked: 'Not marked' }

function DeskEditor({ row }) {
  const { desk, deskActions, evaluator } = useAnalysis()
  const saved = desk?.criteria?.[row.id]
  const [status, setStatus] = useState(saved?.status || 'not_checked')
  const [note, setNote] = useState(saved?.note || '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    setStatus(saved?.status || 'not_checked')
    setNote(saved?.note || '')
    setError('')
  }, [saved?.status, saved?.note, row.id])

  if (!deskActions) return null
  const meta = criterionStatusMeta(status)
  const dirty = status !== (saved?.status || 'not_checked') || note.trim() !== (saved?.note || '').trim()

  const persist = async (nextStatus = status, nextNote = note) => {
    const m = criterionStatusMeta(nextStatus)
    if (m.noteRequired && !nextNote.trim()) {
      setStatus(nextStatus)
      setError(`Add a short note saying ${nextStatus === 'not_met' ? 'why we do not meet this' : 'which document is needed'}.`)
      return
    }
    setSaving(true)
    setError('')
    try {
      await deskActions.updateCriterion(row.id, nextStatus, nextNote.trim())
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="desk-editor pq-mark" onClick={(e) => e.stopPropagation()}>
      <h5 className="pq-mark-title">Can we qualify?</h5>
      <div className="pq-mark-btns" role="group" aria-label={`Mark ${row.title || 'requirement'}`}>
        {CRITERION_STATUSES.filter((s) => s.key !== 'not_checked').map((s) => (
          <button
            key={s.key}
            type="button"
            disabled={saving}
            aria-pressed={status === s.key}
            className={`pq-mark-btn tone-${s.tone} ${status === s.key ? 'active' : ''}`}
            onClick={() => {
              const next = status === s.key ? 'not_checked' : s.key
              setStatus(next)
              setError('')
              if (!criterionStatusMeta(next).noteRequired && note.trim() === (saved?.note || '').trim()) persist(next, note)
            }}
          >
            <Icon name={s.icon} size={14} />{s.label}
          </button>
        ))}
      </div>
      <div className="desk-note-row">
        <textarea
          rows={2}
          value={note}
          aria-label="Note"
          onChange={(e) => { setNote(e.target.value); if (error) setError('') }}
          placeholder={meta.noteRequired
            ? (status === 'not_met' ? 'Why we do not meet this (required)' : 'Which document we still need (required)')
            : 'Note (optional), e.g. audited FY 2024-25 CA certificate ready'}
        />
        <button type="button" className="btn small primary" disabled={saving || (!dirty && !error)} onClick={() => persist(status, note)}>
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
      {error && <p className="small tone-text-bad">{error}</p>}
      <span className="pq-mark-meta">
        {saved?.by
          ? <>Last marked by {saved.by}{saved.at ? ` · ${formatTimestamp(saved.at)}` : ''}</>
          : <>Not marked yet. You are marking as <strong>{evaluator}</strong>.</>}
      </span>
    </div>
  )
}

/** Normalised text for checking whether the headline already carries the value. */
const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9₹%.]+/g, ' ').trim()

/**
 * One-line text for a collapsed row (iTES style): LLM headline (fallback: title), plus " – value" when the headline
 * does not already say it. Exported for search, so the filter matches what the row shows.
 */
export function rowLine(display, row) {
  const t = pqText(display, row)
  const headline = t.headline || 'Requirement'
  const v = norm(t.valueShort)
  // "≥ ₹0" / "≥ 0" (a positive-value rule) says nothing a reader can use in the line; the full rule stays on expand.
  const zero = /^[≥≤]\s*₹?\s*0(\s|$)/.test(t.valueShort.trim())
  // Skip the value when the headline already carries its key figure ("Cash investment – 25%" + "25% of contract value").
  const figure = (t.valueShort.match(/[\d][\d,.]*\s*%?/) || [''])[0].replace(/[,\s]/g, '')
  const hasFigure = figure && norm(headline).replace(/[,\s]/g, '').includes(figure)
  const value = v && !zero && !norm(headline).includes(v) && !hasFigure ? t.valueShort : ''
  return { headline, value, summary: t.summary }
}

function ToCheck({ confidence, covered = [] }) {
  if (confidence?.status !== 'review') return null
  const raw = Array.isArray(confidence.reasons) ? confidence.reasons : []
  // Already listed under "Points to check" with the same reasons: say it once.
  if (raw.length && raw.every((r) => covered.includes(r))) return null
  const reasons = raw.map(reasonLabel)
  return <p className="pq-tocheck">To check against the tender{reasons.length ? `: ${reasons.join('; ')}` : ''}</p>
}

/** "2 points to check" for the collapsed row. */
function pointsLabel(n) {
  return `${n} ${n === 1 ? 'point' : 'points'} to check`
}

/** Unclear / conflicting clauses and items to read on the source page that concern this row. */
function PointsToCheck({ points }) {
  const { view } = useAnalysis()
  if (!points?.length) return null
  const items = view?.review?.items || []
  return (
    <div className="pq-points-block">
      <span className="field-label pq-label">Points to check ({points.length})</span>
      <ul className="pq-points-list">
        {points.map((p) => {
          if (p.kind === 'unclear') {
            const refs = parseRef(p.page, view?.docs?.defaultFile).map((r) => ({ ...r, quote: p.quote }))
            return (
              <li key={p.key} className="pq-point">
                <div className="pq-point-head">
                  <span className="pq-point-kind">{p.origin === 'validation' ? 'Found when cross-checking' : 'Unclear or conflicting clause'}</span>
                  <SourceChips refs={refs} />
                </div>
                <p className="pq-point-text">{p.text}</p>
                {p.quote && <Quote text={p.quote} label="The clause" />}
              </li>
            )
          }
          const values = Object.entries(items.find((it) => it.key === p.key)?.values || {})
          const reasons = (p.reasons || []).map(reasonLabel)
          return (
            <li key={p.key} className="pq-point">
              <div className="pq-point-head">
                <span className="pq-point-kind">Read on the source page</span>
                <SourceChips refs={p.refs} />
              </div>
              <p className="pq-point-text">
                {reasons.length ? `${reasons.join('. ')}.` : 'Check this against the printed page before relying on it.'}
              </p>
              {values.length > 0 && (
                <dl className="pq-point-values">
                  {values.map(([who, v]) => <div key={who}><dt>{humanize(who)}</dt><dd>{str(v)}</dd></div>)}
                </dl>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function Detail({ row, points, summary, evidence }) {
  const { printAll, view, desk } = useAnalysis()
  const saved = desk?.criteria?.[row.id]
  const amended = Boolean(row.originalRequirement || row.subject || row.amendedBy)
  const current = row.currentRequirement || row.requirement
  const hasFacts = row.rule || row.derived.length > 0 || row.formula || row.counting || row.updation
  const hasScope = row.appliesTo.length > 0 || row.lots.length > 0 || row.appliesIf

  return (
    <div className="pq-detail">
      <div className="pq-detail-main">
        {summary && <p className="pq-summary">{summary}</p>}
        {printAll && saved?.note && <p className="pq-print-note"><span className="field-label">Our note</span> {saved.note}</p>}
        <div>
          <span className="field-label pq-label">
            {amended ? `Requirement now${row.amendedByCode ? ` (as amended by ${row.amendedByCode})` : ' (as amended)'}` : 'Requirement'}
          </span>
          <p className="prose">{current || <span className="muted">Not stated</span>}</p>
        </div>

        {evidence && <EvidenceDetail ev={evidence} row={row} />}

        {row.partsActive?.length > 0 && (
          <div>
            <span className="field-label pq-label">Parts of this requirement ({row.partsActive.length})</span>
            <ol className="parts">
              {row.partsActive.map((p, i) => (
                <li key={i}>
                  {(p.rfp_sl_no || p.title) && <strong>{[p.rfp_sl_no, p.title].filter(Boolean).join(' · ')}</strong>}
                  <div>{p.requirement || '—'}</div>
                  {p.rfp_page && <SourceChips refs={parseRef(p.rfp_page, view?.docs?.defaultFile).map((r) => ({ ...r, quote: str(p.requirement) }))} />}
                </li>
              ))}
            </ol>
          </div>
        )}

        {hasFacts && (
          <dl className="kv-inline">
            {row.rule && <div><dt>Threshold</dt><dd className="strong">{row.rule}</dd></div>}
            {row.derived.map((d, i) => (
              <div key={i}>
                <dt>Works out to{d.lot ? ` (lot ${d.lot})` : ''}</dt>
                <dd><span className="strong">{d.text}</span> <span className="muted">from “{d.rule}”{d.formula ? ` = ${d.formula}` : ''}</span></dd>
              </div>
            ))}
            {row.formula && <div><dt>Formula</dt><dd><Value v={row.formula} /></dd></div>}
            {row.counting && <div><dt>What counts</dt><dd>{row.counting}</dd></div>}
            {row.updation && <div><dt>Updating past values</dt><dd>{row.updation}</dd></div>}
          </dl>
        )}

        {row.personnel.length > 0 && <div><span className="field-label pq-label">Personnel</span><Value v={row.personnel} /></div>}
        {row.equipment.length > 0 && <div><span className="field-label pq-label">Equipment</span><Value v={row.equipment} /></div>}
        {row.certifications.length > 0 && <div><span className="field-label pq-label">Certifications</span><Value v={row.certifications} /></div>}

        <div>
          <span className="field-label pq-label">Evidence to submit</span>
          <p className="prose">{row.evidence || <span className="muted">Not stated</span>}</p>
        </div>

        {hasScope && (
          <dl className="kv-inline">
            {row.appliesTo.length > 0 && <div><dt>Applies to</dt><dd>{row.appliesTo.map(humanize).join(', ')}</dd></div>}
            {row.lots.length > 0 && <div><dt>Lots</dt><dd>{row.lots.join(', ')}</dd></div>}
            {row.appliesIf && <div><dt>Applies if</dt><dd>{row.appliesIf}</dd></div>}
          </dl>
        )}
        {row.extra.length > 0 && (
          <dl className="kv-inline">{row.extra.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        )}

        {(amended || row.partsSuperseded?.length > 0) && (
          <div className="pq-history">
            <div className="pq-history-head">
              <span className="field-label pq-label">Amendment history</span>
              {(row.subject || row.amendedBy) && <AmendedChip subject={row.subject} by={row.amendedBy} label="See in Amendments" />}
            </div>
            {row.originalRequirement && (
              <div className="pq-history-step">
                <span className="pq-history-tag">Original</span>
                <p className="struck">{row.originalRequirement}</p>
              </div>
            )}
            {(row.amendmentText || row.amendedBy) && (
              <div className="pq-history-step">
                <span className="pq-history-tag is-new">{row.amendedByCode || 'Amended'}</span>
                <p>
                  {row.amendmentText && row.amendmentText !== current
                    ? row.amendmentText
                    : <span className="muted">The requirement above is the amended wording.</span>}
                  {row.amendedBy && <span className="muted"> Changed by {row.amendedBy}.</span>}
                </p>
              </div>
            )}
            {row.partsSuperseded?.length > 0 && (
              <Disclosure summary={`Earlier tender clauses replaced by this amendment (${row.partsSuperseded.length})`}>
                <ol className="parts">
                  {row.partsSuperseded.map((p, i) => (
                    <li key={i}>
                      {(p.rfp_sl_no || p.title) && <strong>{[p.rfp_sl_no, p.title].filter(Boolean).join(' · ')}: </strong>}
                      <span className="struck">{p.requirement || '—'}</span>
                      {p.rfp_page && <> <SourceChips refs={parseRef(p.rfp_page, view?.docs?.defaultFile).map((r) => ({ ...r, quote: str(p.requirement) }))} /></>}
                    </li>
                  ))}
                </ol>
              </Disclosure>
            )}
          </div>
        )}

        <div className="pq-source">
          <span className="field-label pq-label">Where it is in the tender</span>
          <SourceChips refs={row.refs} max={8} />
          <Quote text={row.quote} />
          <SourceNote status={row.evidenceStatus} verification={row.verification} cited={row.pageCitedByModel} />
          <ToCheck confidence={row.confidence} covered={(points || []).filter((p) => p.kind === 'read').flatMap((p) => p.reasons || [])} />
        </div>

        <PointsToCheck points={points} />

        {row.clauseText && (
          <Disclosure summary="Full clause text from the tender">
            <pre className="clause">{row.clauseText}</pre>
          </Disclosure>
        )}
      </div>

      {!printAll && <div className="pq-detail-side"><DeskEditor row={row} /></div>}
    </div>
  )
}

function Row({ row, points, open, onToggle, onOpen, focused, showStage, showDesk, evidence }) {
  const { desk, printAll, display } = useAnalysis()
  const saved = desk?.criteria?.[row.id]
  const status = saved?.status || 'not_checked'
  const stMeta = criterionStatusMeta(status)
  const line = rowLine(display, row)
  const amended = Boolean(row.subject || row.amendedBy || row.originalRequirement)
  const showPill = showDesk || (printAll && status !== 'not_checked')
  const fullLine = `${line.headline}${line.value ? ` – ${line.value}` : ''}`

  return (
    <li
      id={`item-${row.id}`}
      data-item={`pq:${row.id}`}
      className={`pq-item ${open ? 'open' : ''} ${focused ? 'focused' : ''} ${row.inactive ? 'inactive' : ''}`}
    >
      <div
        className="pq-row"
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={onToggle}
        onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onToggle() } }}
      >
        <span className="pq-code">{row.serial || '—'}</span>
        <div className="pq-main">
          <p className="pq-line" title={open || printAll ? undefined : fullLine}>
            <span className="pq-title">
              {line.headline}
              {line.value && <span className="pq-value"> – {line.value}</span>}
            </span>
            {amended && <span className="pq-amended">Amended</span>}
            {showStage && <span className="pq-stage">{stageLabel(row.stage)}</span>}
            {row.inactive && <span className="pq-stage">{humanize(row.status)}</span>}
            {!open && points?.length > 0 && (
              <span className="pq-points" title="Unclear clauses or items to read on the source page. Open the requirement to see them.">
                <span className="pq-points-dot" aria-hidden="true" />{pointsLabel(points.length)}
              </span>
            )}
            {evidence && <EvidenceTag ev={evidence} row={row} />}
          </p>
        </div>
        <div className="pq-side">
          {showPill && (
            printAll ? (
              <span className={`chip tone-${stMeta.tone}`}>{PILL_LABEL[status]}</span>
            ) : (
              <button
                type="button"
                className={`chip tone-${stMeta.tone} pq-status`}
                title={status === 'not_checked'
                  ? 'Open to mark this requirement'
                  : `${stMeta.label}${saved?.by ? ` · marked by ${saved.by}` : ''}${saved?.note ? `. Note: ${saved.note}` : ''}. Open to change`}
                onClick={(e) => { e.stopPropagation(); onOpen() }}
              >
                {status !== 'not_checked' && <Icon name={stMeta.icon} size={12} />}
                {PILL_LABEL[status]}
              </button>
            )
          )}
          <SourceChips refs={row.refs} max={1} />
        </div>
        <Icon name="chevron" size={16} className="pq-chev" />
      </div>
      {open && <Detail row={row} points={points} summary={line.summary} evidence={evidence} />}
    </li>
  )
}

export function CriteriaTable({ rows, grouped = true, showStage = false, emptyText = 'No requirements in this view.', points, evidence = null }) {
  const { focus, printAll, deskActions, view } = useAnalysis()
  // Callers that already placed the points pass them in; otherwise place them here (once per view).
  const ownPoints = useMemo(() => (points ? null : placePoints(view)), [points, view])
  const byRow = (points || ownPoints)?.byRow || {}
  const showDesk = Boolean(deskActions) && !printAll
  const [open, setOpen] = useState(() => new Set(focus ? [focus] : []))

  useEffect(() => {
    if (!focus || !rows.some((r) => r.id === focus)) return
    setOpen((s) => new Set([...s, focus]))
    const t = window.setTimeout(() => document.getElementById(`item-${focus}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 60)
    return () => window.clearTimeout(t)
  }, [focus, rows])

  const groups = useMemo(() => {
    if (!grouped) return [{ key: 'all', label: null, rows }]
    return CATEGORY_GROUPS.map((g) => ({ ...g, rows: rows.filter((r) => r.group === g.key) })).filter((g) => g.rows.length)
  }, [rows, grouped])

  const toggle = (id) => setOpen((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const openOne = (id) => setOpen((s) => new Set([...s, id]))
  const allOpen = rows.every((r) => open.has(r.id))

  if (!rows.length) return <Empty>{emptyText}</Empty>

  return (
    <div className="pq-card">
      {!printAll && (
        <div className="pq-card-head table-tools">
          <span className="pq-card-sub">
            {rows.length} {rows.length === 1 ? 'requirement' : 'requirements'}. Open one to read it in full{showDesk ? ' and mark it' : ''}.
          </span>
          <button
            type="button"
            className="btn small ghost"
            onClick={() => setOpen(allOpen ? new Set() : new Set(rows.map((r) => r.id)))}
          >
            {allOpen ? 'Collapse all' : 'Expand all'}
          </button>
        </div>
      )}
      {groups.map((g) => (
        <section key={g.key} className="pq-group">
          {g.label && (
            <h4 className="pq-group-head">
              <span>{g.label}</span>
              <span className="pq-group-count">{g.rows.length}</span>
            </h4>
          )}
          <ul className="pq-list">
            {g.rows.map((row) => (
              <Row
                key={row.id}
                row={row}
                points={byRow[row.id]}
                open={open.has(row.id) || printAll}
                focused={focus === row.id}
                showStage={showStage}
                showDesk={showDesk}
                evidence={evidence}
                onToggle={() => toggle(row.id)}
                onOpen={() => openOne(row.id)}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}
