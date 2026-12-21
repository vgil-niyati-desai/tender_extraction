import { Fragment, useEffect, useMemo, useState } from 'react'
import { CRITERION_STATUSES, criterionStatusMeta, formatTimestamp } from '../lib/desk.js'
import { CATEGORY_GROUPS, humanize, stageLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import {
  AmendedChip, CheckFlag, Chip, Disclosure, Empty, Icon, Quote, SourceChips, SourceNote, useAnalysis, Value,
} from '../components/ui.jsx'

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
      setError(`Add a short note explaining ${nextStatus === 'not_met' ? 'why we do not meet this' : 'which document is needed'}.`)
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
    <div className="desk-editor" onClick={(e) => e.stopPropagation()}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span className="label" style={{ marginBottom: 0 }}>Can we qualify? (Company check)</span>
        {saved?.by && (
          <span className="small muted">Saved by {saved.by}{saved.at ? ` · ${formatTimestamp(saved.at)}` : ''}</span>
        )}
      </div>
      <div className="desk-pills" role="group" aria-label={`Eligibility status for ${row.title}`}>
        {CRITERION_STATUSES.map((s) => (
          <button
            key={s.key}
            type="button"
            disabled={saving}
            className={`desk-pill tone-${s.tone} ${status === s.key ? 'active' : ''}`}
            onClick={() => {
              setStatus(s.key)
              setError('')
              if (!s.noteRequired && note.trim() === (saved?.note || '').trim()) {
                persist(s.key, note)
              }
            }}
          >
            <Icon name={s.icon} size={13} />{s.label}
          </button>
        ))}
      </div>
      <div className="desk-note-row">
        <textarea
          rows={2}
          value={note}
          onChange={(e) => { setNote(e.target.value); if (error) setError('') }}
          placeholder={meta.noteRequired ? 'Required note: explain gap or missing document…' : 'Optional note (e.g., audited FY24-25 CA certificate ready)…'}
        />
        <button
          type="button"
          className="btn small primary"
          disabled={saving || (!dirty && !error)}
          onClick={() => persist(status, note)}
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
      {error && <p className="small tone-text-bad">{error}</p>}
      <span className="small muted">Recorded as <strong>{evaluator}</strong>.</span>
    </div>
  )
}

function Detail({ row }) {
  const { printAll, view } = useAnalysis()
  const isAmended = Boolean(row.originalRequirement || row.subject || row.amendedBy)
  return (
    <div className="detail-grid">
      <div className="detail-main">
        <div className={`req-current-box ${isAmended ? 'is-amended' : ''}`}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
            <span className={`label ${isAmended ? 'current' : ''}`} style={{ marginBottom: 0 }}>
              {isAmended ? `Current applicable requirement${row.amendedByCode ? ` (per ${row.amendedByCode})` : ''}` : 'Requirement'}
            </span>
            {(row.subject || row.amendedBy) && <AmendedChip subject={row.subject} by={row.amendedBy} label="View amendment history" />}
          </div>
          <p className="prose">{row.currentRequirement || row.requirement || '—'}</p>
          {row.amendmentText && row.amendmentText !== row.currentRequirement && row.amendmentText !== row.requirement && (
            <p className="small muted" style={{ marginTop: 6 }}><strong>Amendment wording:</strong> {row.amendmentText}</p>
          )}
        </div>

        {(row.originalRequirement || row.partsSuperseded?.length > 0) && (
          <div className="req-original-box">
            <span className="label">Original wording (superseded by amendment)</span>
            {row.originalRequirement && <p className="struck">{row.originalRequirement}</p>}
            {row.partsSuperseded?.length > 0 && (
              <Disclosure summary={`Earlier RFP clauses superseded by this amendment (${row.partsSuperseded.length})`}>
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

        {row.partsActive?.length > 0 && (
          <div>
            <span className="label">Parts of this requirement ({row.partsActive.length})</span>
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

        {(row.rule || row.derived.length > 0 || row.formula || row.counting || row.updation) && (
          <dl className="kv-inline">
            {row.rule && <div><dt>Threshold</dt><dd className="num strong">{row.rule}</dd></div>}
            {row.derived.map((d, i) => (
              <div key={i}>
                <dt>Derived value{d.lot ? ` (lot ${d.lot})` : ''}</dt>
                <dd><span className="num strong">{d.text}</span> <span className="muted">from “{d.rule}”{d.formula ? ` = ${d.formula}` : ''}</span></dd>
              </div>
            ))}
            {row.formula && <div><dt>Formula</dt><dd><Value v={row.formula} /></dd></div>}
            {row.counting && <div><dt>What counts</dt><dd>{row.counting}</dd></div>}
            {row.updation && <div><dt>Updating past values</dt><dd>{row.updation}</dd></div>}
          </dl>
        )}

        {row.personnel.length > 0 && <div><span className="label">Personnel</span><Value v={row.personnel} /></div>}
        {row.equipment.length > 0 && <div><span className="label">Equipment</span><Value v={row.equipment} /></div>}
        {row.certifications.length > 0 && <div><span className="label">Certifications</span><Value v={row.certifications} /></div>}

        {(row.appliesTo.length > 0 || row.lots.length > 0 || row.appliesIf) && (
          <dl className="kv-inline">
            {row.appliesTo.length > 0 && <div><dt>Applies to</dt><dd>{row.appliesTo.map(humanize).join(', ')}</dd></div>}
            {row.lots.length > 0 && <div><dt>Lots</dt><dd>{row.lots.join(', ')}</dd></div>}
            {row.appliesIf && <div><dt>Applies if</dt><dd>{row.appliesIf}</dd></div>}
          </dl>
        )}
        {row.extra.length > 0 && (
          <dl className="kv-inline">{row.extra.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        )}
      </div>

      <div className="detail-side">
        {!printAll && <DeskEditor row={row} />}
        <div>
          <span className="label">Evidence to submit</span>
          <p>{row.evidence || <span className="muted">Not stated</span>}</p>
        </div>
        <div>
          <span className="label">Source in tender</span>
          <div style={{ display: 'grid', gap: 6 }}>
            <SourceChips refs={row.refs} />
            <Quote text={row.quote} />
            <SourceNote status={row.evidenceStatus} verification={row.verification} cited={row.pageCitedByModel} />
            <CheckFlag confidence={row.confidence} />
          </div>
        </div>
        {row.clauseText && (
          <Disclosure summary="Full clause text from the tender">
            <pre className="clause">{row.clauseText}</pre>
          </Disclosure>
        )}
      </div>
    </div>
  )
}

function Row({ row, open, onToggle, focused, showStage, showDesk }) {
  const { desk, deskActions } = useAnalysis()
  const saved = desk?.criteria?.[row.id]
  const stMeta = criterionStatusMeta(saved?.status || 'not_checked')
  const threshold = row.rule || row.derived[0]?.text || (row.figures.length > 0 ? row.figures.join(' · ') : '')

  const quickMeet = async (e) => {
    e.stopPropagation()
    if (!deskActions) return
    const next = saved?.status === 'meets' ? 'not_checked' : 'meets'
    try { await deskActions.updateCriterion(row.id, next, saved?.note || '') } catch { /* handled in detail */ }
  }

  return (
    <Fragment>
      <tr
        id={`item-${row.id}`}
        data-item={`pq:${row.id}`}
        className={`crit-row ${open ? 'open' : ''} ${focused ? 'focused' : ''} ${row.inactive ? 'inactive' : ''} ${row.confidence.status === 'review' ? 'is-review' : ''}`}
        onClick={onToggle}
      >
        <td className="c-toggle">
          <button type="button" className="row-toggle" aria-expanded={open} aria-label={`Details of ${row.title || row.serial || 'requirement'}`}
            onClick={(e) => { e.stopPropagation(); onToggle() }}>
            <Icon name="chevron" size={14} className="rot" />
          </button>
        </td>
        <td className="c-sl num">{row.serial || '—'}</td>
        <td className="c-req">
          <div className="req-head">
            <strong>{row.title || 'Requirement'}</strong>
            {showStage && <Chip tone={row.stage === 'bid' ? 'info' : 'muted'}>{stageLabel(row.stage)}</Chip>}
            {row.inactive && <Chip tone="muted">{humanize(row.status)}</Chip>}
            {(row.subject || row.amendedBy) && <AmendedChip subject={row.subject} by={row.amendedBy} />}
            <CheckFlag confidence={row.confidence} inline />
          </div>
          {threshold && <div className="req-threshold num">{threshold}</div>}
          <p className="req-body-preview">{row.currentRequirement || row.requirement}</p>
          <div className="req-meta-line">
            {row.evidence && <span><strong>Evidence:</strong> {row.evidence.length > 110 ? `${row.evidence.slice(0, 108)}…` : row.evidence}</span>}
            {row.appliesTo.length > 0 && <span>Applies to: {row.appliesTo.map(humanize).join(', ')}</span>}
          </div>
        </td>
        <td className="c-src">
          <SourceChips refs={row.refs} max={2} />
        </td>
        {showDesk && (
          <td className="c-desk" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-start' }}>
              <div className="desk-pills">
                <button
                  type="button"
                  className={`desk-pill tone-ok ${saved?.status === 'meets' ? 'active' : ''}`}
                  title="Mark as Meets"
                  onClick={quickMeet}
                >
                  <Icon name="checkCircle" size={12} />Meets
                </button>
                <button
                  type="button"
                  className={`desk-pill tone-${saved?.status === 'not_met' ? 'bad active' : saved?.status === 'need_doc' ? 'warn active' : 'muted'}`}
                  title="Record gap or missing document with a note"
                  onClick={onToggle}
                >
                  {saved?.status === 'not_met' ? "Doesn't meet" : saved?.status === 'need_doc' ? 'Need doc' : 'Flag / note'}
                </button>
              </div>
              {saved?.note && (
                <span className={`small tone-text-${stMeta.tone}`} title={saved.note} style={{ maxWidth: 168, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {saved.note}
                </span>
              )}
            </div>
          </td>
        )}
      </tr>
      {open && (
        <tr className="detail-row">
          <td colSpan={showDesk ? 5 : 4}><Detail row={row} /></td>
        </tr>
      )}
    </Fragment>
  )
}

export function CriteriaTable({ rows, grouped = true, showStage = false, emptyText = 'No requirements in this view.' }) {
  const { focus, printAll, deskActions } = useAnalysis()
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
  const expandAll = () => setOpen(new Set(rows.map((r) => r.id)))
  const collapseAll = () => setOpen(new Set())

  if (!rows.length) return <Empty>{emptyText}</Empty>
  const colSpan = showDesk ? 5 : 4

  return (
    <div className="section" style={{ gap: 10 }}>
      <div className="table-tools">
        <span className="muted small">
          {rows.length} {rows.length === 1 ? 'requirement' : 'requirements'} · click any row for full wording, source quote, and eligibility check
        </span>
        <span className="spacer" />
        <button type="button" className="btn small ghost" onClick={expandAll}>Expand all</button>
        <button type="button" className="btn small ghost" onClick={collapseAll}>Collapse all</button>
      </div>
      <div className="table-wrap">
        <table className="crit-table">
          <thead>
            <tr>
              <th className="c-toggle" />
              <th className="c-sl">Sl</th>
              <th>Requirement &amp; threshold</th>
              <th className="c-src">Source</th>
              {showDesk && <th className="c-desk">Can we qualify?</th>}
            </tr>
          </thead>
          {groups.map((g) => (
            <tbody key={g.key}>
              {g.label && (
                <tr className="group-row">
                  <td colSpan={colSpan}>
                    <span>{g.label}</span>
                    <span className="count">{g.rows.length}</span>
                    {g.rows.some((r) => r.confidence.status === 'review') && (
                      <Chip tone="warn" icon="flag">{g.rows.filter((r) => r.confidence.status === 'review').length} to check</Chip>
                    )}
                  </td>
                </tr>
              )}
              {g.rows.map((row) => (
                <Row
                  key={row.id}
                  row={row}
                  open={open.has(row.id) || printAll}
                  focused={focus === row.id}
                  showStage={showStage}
                  showDesk={showDesk}
                  onToggle={() => toggle(row.id)}
                />
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </div>
  )
}
