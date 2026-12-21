import { Fragment, useEffect, useMemo, useState } from 'react'
import { fmtNum, humanize, MODES, num } from '../lib/format.js'
import { walk } from '../lib/tqTree.js'
import {
  AmendedChip, Card, CheckFlag, Chip, Disclosure, Empty, Icon, Lead, Quote, SourceChips, SourceNote, useAnalysis, Value,
} from '../components/ui.jsx'

function slabRange(s) {
  const lo = num(s.min)
  const hi = num(s.max)
  if (lo === null && hi === null) return ''
  if (lo !== null && hi !== null) return `${fmtNum(lo)} – ${fmtNum(hi)}`
  return lo !== null ? `≥ ${fmtNum(lo)}` : `≤ ${fmtNum(hi)}`
}

function SelfScoreInput({ node }) {
  const { desk, deskActions } = useAnalysis()
  const saved = node.id ? desk?.scores?.[node.id] : null
  const [val, setVal] = useState(saved?.marks !== undefined && saved?.marks !== null ? String(saved.marks) : '')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    setVal(saved?.marks !== undefined && saved?.marks !== null ? String(saved.marks) : '')
    setErr('')
  }, [saved?.marks, node.id])

  if (!deskActions || !node.id || node.qualitative || node.children.length > 0) return null
  const max = node.effective > 0 ? node.effective : null

  const commit = async (raw) => {
    const trimmed = String(raw).trim()
    const currentSaved = saved?.marks !== undefined && saved?.marks !== null ? String(saved.marks) : ''
    if (trimmed === currentSaved) return
    if (trimmed === '') {
      setSaving(true)
      setErr('')
      try { await deskActions.updateScore(node.id, null, '') } catch (e) { setErr(e.message) } finally { setSaving(false) }
      return
    }
    const parsed = Number(trimmed)
    if (!Number.isFinite(parsed) || parsed < 0 || (max !== null && parsed > max)) {
      setErr(max !== null ? `0–${fmtNum(max)}` : '≥ 0')
      return
    }
    setSaving(true)
    setErr('')
    try { await deskActions.updateScore(node.id, parsed, saved?.note || '') } catch (e) { setErr(e.message) } finally { setSaving(false) }
  }

  return (
    <div onClick={(e) => e.stopPropagation()} style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-end', gap: 2 }}>
      <div className="score-input-wrap">
        <input
          type="number"
          step="0.5"
          min="0"
          max={max ?? undefined}
          className="score-input"
          aria-label={`Self-score for ${node.title}`}
          placeholder="—"
          value={val}
          disabled={saving}
          onChange={(e) => { setVal(e.target.value); if (err) setErr('') }}
          onBlur={() => commit(val)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.currentTarget.blur() } }}
        />
        {max !== null && <span className="small muted num">/ {fmtNum(max)}</span>}
      </div>
      {err && <span className="small tone-text-bad">{err}</span>}
    </div>
  )
}

function LeafDetail({ node }) {
  const d = node.detail
  const { desk, deskActions, printAll } = useAnalysis()
  const saved = node.id ? desk?.scores?.[node.id] : null
  const [note, setNote] = useState(saved?.note || '')
  const [saving, setSaving] = useState(false)
  useEffect(() => { setNote(saved?.note || '') }, [saved?.note, node.id])

  if (!d) return null
  const isAmended = Boolean(d.requirementBefore || d.subject || d.amendedBy)

  const saveNote = async () => {
    if (!deskActions || !node.id || saved?.marks === undefined || saved?.marks === null) return
    setSaving(true)
    try { await deskActions.updateScore(node.id, saved.marks, note.trim()) } finally { setSaving(false) }
  }

  return (
    <div className="detail-grid">
      <div className="detail-main">
        <div className={`req-current-box ${isAmended ? 'is-amended' : ''}`}>
          <span className={`label ${isAmended ? 'current' : ''}`}>
            {isAmended ? 'Current scoring rule' : 'How it is scored'}
          </span>
          <p className="prose">{d.description || '—'}</p>
          {d.amendmentText && d.amendmentText !== d.description && (
            <p className="small muted" style={{ marginTop: 6 }}><strong>Amendment wording:</strong> {d.amendmentText}</p>
          )}
        </div>
        {d.requirementBefore && (
          <div className="req-original-box">
            <span className="label">Original wording (before amendment)</span>
            <p className="struck">{d.requirementBefore}</p>
          </div>
        )}
        {d.slabs.length > 0 && (
          <div>
            <span className="label">Scoring slabs</span>
            <div className="table-wrap">
              <table className="mini">
                <thead><tr><th>Slab</th><th>Range</th><th className="r">Marks</th></tr></thead>
                <tbody>
                  {d.slabs.map((s, i) => (
                    <tr key={i}>
                      <td>{s.label || '—'}</td>
                      <td className="num">{slabRange(s) || <span className="muted">—</span>}</td>
                      <td className="r num strong">{fmtNum(s.marks)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
        {d.perUnit && (
          <p className="small">
            <Icon name="info" size={13} /> {fmtNum(d.perUnit.marks)} marks per {d.perUnit.unit || 'unit'}
            {d.perUnit.cap !== null && `, capped at ${fmtNum(d.perUnit.cap)} marks`}
          </p>
        )}
        {node.pipelineWarning && (
          <p className="banner warn"><Icon name="alert" size={14} /><span>{node.pipelineWarning}</span></p>
        )}
        {d.extra.length > 0 && (
          <dl className="kv-inline">{d.extra.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        )}
      </div>

      <div className="detail-side">
        {!printAll && deskActions && node.id && !node.qualitative && !node.children.length && (
          <div className="desk-editor" onClick={(e) => e.stopPropagation()}>
            <span className="label" style={{ marginBottom: 0 }}>Self-score basis (optional note)</span>
            <div className="desk-note-row">
              <input
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={saved ? 'Note on why we expect these marks…' : 'Enter a self-score above first to attach a note'}
                disabled={!saved || saving}
              />
              <button
                type="button"
                className="btn small"
                disabled={!saved || saving || note.trim() === (saved?.note || '').trim()}
                onClick={saveNote}
              >
                Save note
              </button>
            </div>
          </div>
        )}
        <div>
          <span className="label">Evidence to submit</span>
          <p>{d.evidence || <span className="muted">Not stated</span>}</p>
        </div>
        <div>
          <span className="label">Source in tender</span>
          <div style={{ display: 'grid', gap: 6 }}>
            <SourceChips refs={d.refs} />
            <Quote text={d.quote} />
            <SourceNote status={d.evidenceStatus} verification={d.verification} cited={d.pageCitedByModel} />
            <CheckFlag confidence={d.confidence} />
          </div>
        </div>
        {d.clauseText && (
          <Disclosure summary="Full clause text from the tender">
            <pre className="clause">{d.clauseText}</pre>
          </Disclosure>
        )}
      </div>
    </div>
  )
}

function NodeRows({ node, depth, open, toggle, focus, showSelf }) {
  const { desk } = useAnalysis()
  const isOpen = open.has(node.key)
  const d = node.detail
  const hasKids = node.children.length > 0
  const expandable = hasKids || Boolean(d)
  const modeInfo = d?.mode ? MODES[d.mode] : null

  // Compute group self-score roll-up if any child is scored
  let groupSelf = null
  if (hasKids && desk?.scores) {
    let sum = 0
    let any = false
    walk(node.children, (c) => {
      if (!c.children.length && c.id && desk.scores[c.id] && num(desk.scores[c.id].marks) !== null) {
        sum += num(desk.scores[c.id].marks)
        any = true
      }
    })
    if (any) groupSelf = Math.round(sum * 100) / 100
  }

  return (
    <Fragment>
      <tr
        id={node.id ? `item-${node.id}` : undefined}
        data-item={node.id && node.row ? `tq:${node.id}` : undefined}
        className={`tq-row depth-${Math.min(depth, 3)} ${hasKids ? 'is-group' : ''} ${isOpen ? 'open' : ''} ${focus && node.rowIds.includes(focus) && node.id === focus ? 'focused' : ''} ${d?.confidence.status === 'review' ? 'is-review' : ''}`}
        onClick={() => expandable && toggle(node.key)}
      >
        <td className="c-sl num" style={{ paddingLeft: `${10 + depth * 18}px`, width: 92 }}>
          {expandable && <Icon name="chevron" size={14} className="rot" />} {node.serial || '—'}
        </td>
        <td>
          <div className="req-head">
            <strong>{node.title}</strong>
            {modeInfo && !hasKids && <Chip tone="muted" title={modeInfo.title}>{modeInfo.label}</Chip>}
            {!hasKids && d?.slabs?.length > 0 && <Chip tone="info">{d.slabs.length} {d.slabs.length === 1 ? 'slab' : 'slabs'}</Chip>}
            {!hasKids && d?.perUnit && <Chip tone="info">{fmtNum(d.perUnit.marks)}/{d.perUnit.unit || 'unit'}</Chip>}
            {node.qualitative && <Chip tone="muted">Unscored</Chip>}
            {d?.subject && <AmendedChip subject={d.subject} by={d.amendedBy} />}
            {node.mismatch && (
              <Chip tone="warn" icon="alert" title="The marks of the sub-criteria do not add up to this criterion's stated marks">
                Sub-criteria total {fmtNum(node.mismatch.childSum)} (stated {fmtNum(node.mismatch.stated)})
              </Chip>
            )}
            {!node.mismatch && node.pipelineWarning && hasKids && <Chip tone="warn" icon="alert">{node.pipelineWarning}</Chip>}
            {d && <CheckFlag confidence={d.confidence} inline />}
          </div>
          {hasKids && (
            <p className="small muted" style={{ marginTop: 2 }}>
              {node.children.length} sub-criteria{node.row?.is_group ? ' · marks carried by sub-criteria' : ''}
            </p>
          )}
          {!hasKids && d?.description && <p className="req-body-preview">{d.description}</p>}
        </td>
        <td className="c-marks num">
          <span className={`marks ${hasKids ? 'marks-group' : ''}`}>{node.qualitative ? '—' : fmtNum(node.effective)}</span>
          {hasKids && node.stated === null && <span className="small muted" title="Sum of sub-criteria"> Σ</span>}
        </td>
        {showSelf && (
          <td className="c-self num">
            {hasKids
              ? (groupSelf !== null ? <span className="strong">{fmtNum(groupSelf)}</span> : <span className="muted">—</span>)
              : <SelfScoreInput node={node} />}
          </td>
        )}
        <td className="c-src">{d ? <SourceChips refs={d.refs} max={2} /> : null}</td>
      </tr>
      {isOpen && d && (!hasKids || node.row) && (
        <tr className="detail-row"><td colSpan={showSelf ? 5 : 4}><LeafDetail node={node} /></td></tr>
      )}
      {isOpen && node.children.map((c) => (
        <NodeRows key={c.key} node={c} depth={depth + 1} open={open} toggle={toggle} focus={focus} showSelf={showSelf} />
      ))}
    </Fragment>
  )
}

function MarksBar({ tree, total }) {
  const sum = tree.reduce((s, n) => s + (n.effective || 0), 0) || 1
  const scale = Math.max(sum, total || 0)
  return (
    <div className="marks-bar" aria-label="Share of technical marks by criterion">
      {tree.filter((n) => n.effective > 0).map((n, i) => (
        <span
          key={n.key}
          className={`seg seg-${i % 6}`}
          style={{ width: `${(n.effective / scale) * 100}%` }}
          title={`${n.serial} ${n.title}: ${fmtNum(n.effective)} marks`}
        >
          <span className="seg-label">{n.serial} · {fmtNum(n.effective)}</span>
        </span>
      ))}
    </div>
  )
}

export default function Technical() {
  const { view, readiness, deskActions, focus, printAll } = useAnalysis()
  const { tree, totals, personnel, rows, categoryMinimums, qualitative } = view.technical
  const method = view.method
  const showSelf = Boolean(deskActions) && !printAll
  const allKeys = useMemo(() => { const k = []; walk(tree, (n) => k.push(n.key)); return k }, [tree])
  const [open, setOpen] = useState(() => new Set(tree.filter((n) => n.children.length).map((n) => n.key)))

  useEffect(() => {
    if (!focus) return
    const keys = []
    walk(tree, (n) => { if (n.rowIds.includes(focus)) keys.push(n.key) })
    setOpen((s) => new Set([...s, ...keys]))
    const t = window.setTimeout(() => document.getElementById(focus === 'total' ? 'tq-total' : `item-${focus}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 60)
    return () => window.clearTimeout(t)
  }, [focus, tree])

  const shown = printAll ? new Set(allKeys) : open
  const toggle = (k) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n })
  const weights = num(method.technical_weight) !== null && num(method.commercial_weight) !== null
  const techSelf = readiness?.technical

  return (
    <div className="section">
      <Lead>Where can we score? Inspect criteria, numbered sub-criteria, scoring slabs, key personnel marks, and optionally enter VGIL&apos;s self-assessment against the qualifying minimum.</Lead>

      {!rows ? (
        <Empty>No technical scoring in this tender{method.type ? ` (${method.type})` : ''}. Bids are evaluated on eligibility and price.</Empty>
      ) : (
        <>
          <div className={`total-card ${totals.totalMismatch || totals.mismatches.length ? 'warn' : 'ok'}`} id="tq-total">
            <div className="total-main">
              <span className="label" style={{ marginBottom: 0 }}>Total technical marks</span>
              <span className="total-num num">
                {fmtNum(totals.computed)}
                {totals.stated !== null && <span className="of"> / {fmtNum(totals.stated)} stated</span>}
              </span>
              {totals.totalMismatch ? (
                <span className="status-line warn">
                  <Icon name="alert" size={14} />Criteria add up to {fmtNum(totals.computed)}, whereas the tender states {fmtNum(totals.stated)} — check the source schedule
                </span>
              ) : totals.stated !== null ? (
                <span className="status-line ok"><Icon name="check" size={14} />Top-level criteria add up to the stated total</span>
              ) : (
                <span className="small muted">No grand total stated in the tender</span>
              )}
              {totals.mismatches.length > 0 && (
                <span className="status-line warn">
                  <Icon name="alert" size={14} />
                  {totals.mismatches.length} {totals.mismatches.length > 1 ? 'criteria' : 'criterion'} where sub-criteria do not match the parent: {totals.mismatches.map((m) => `${m.serial} (${fmtNum(m.childSum)} vs ${fmtNum(m.stated)})`).join(', ')}
                </span>
              )}
              {showSelf && techSelf && techSelf.scoredCount > 0 && (
                <span className={`status-line ${techSelf.meetsMin === false ? 'bad' : 'ok'}`}>
                  <Icon name={techSelf.meetsMin === false ? 'alert' : 'checkCircle'} size={14} />
                  Our self-score: {fmtNum(techSelf.selfScore)}{techSelf.statedTotal ? ` / ${fmtNum(techSelf.statedTotal)}` : ''} ({techSelf.scoredCount}/{techSelf.leafCount} items scored)
                  {techSelf.minTech !== null && (
                    techSelf.meetsMin
                      ? ` · +${fmtNum(Math.round((techSelf.selfScore - techSelf.minTech) * 100) / 100)} above qualifying minimum (${fmtNum(techSelf.minTech)})`
                      : ` · ${fmtNum(Math.round((techSelf.minTech - techSelf.selfScore) * 100) / 100)} below qualifying minimum (${fmtNum(techSelf.minTech)})`
                  )}
                </span>
              )}
            </div>
            <dl className="total-facts">
              <div><dt>Min to qualify</dt><dd className="num">{method.min_technical_score ?? '—'}</dd></div>
              <div><dt>Tech : Fin</dt><dd className="num">{weights ? `${Math.round(num(method.technical_weight) * 100)} : ${Math.round(num(method.commercial_weight) * 100)}` : '—'}</dd></div>
              <div><dt>Criteria / items</dt><dd className="num">{totals.criteria} / {totals.leaves}</dd></div>
            </dl>
          </div>

          <MarksBar tree={tree} total={totals.stated} />

          <div className="table-tools">
            <span className="muted small">
              {totals.leaves} scored items · click any row to inspect scoring slabs and evidence{showSelf ? ' · enter self-scores inline' : ''}
            </span>
            <span className="spacer" />
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set(allKeys))}>Expand all</button>
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set())}>Collapse all</button>
          </div>

          <div className="table-wrap">
            <table className="tq-table">
              <thead>
                <tr>
                  <th style={{ width: 92 }}>Sl</th>
                  <th>Criterion &amp; scoring</th>
                  <th className="c-marks">Marks</th>
                  {showSelf && <th className="c-self">Our score</th>}
                  <th className="c-src">Source</th>
                </tr>
              </thead>
              <tbody>
                {tree.map((n) => (
                  <NodeRows key={n.key} node={n} depth={0} open={shown} toggle={toggle} focus={focus} showSelf={showSelf} />
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td />
                  <td><strong>Total</strong></td>
                  <td className="c-marks num">
                    <strong>{fmtNum(totals.computed)}</strong>
                    {totals.stated !== null && <span className="small muted"> / {fmtNum(totals.stated)}</span>}
                  </td>
                  {showSelf && (
                    <td className="c-self num">
                      {techSelf?.scoredCount > 0
                        ? <strong className={techSelf.meetsMin === false ? 'tone-text-bad' : 'tone-text-ok'}>{fmtNum(techSelf.selfScore)}</strong>
                        : <span className="muted">—</span>}
                    </td>
                  )}
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="small muted">
            Σ = criterion marks rolled up from its sub-criteria. Sub-criteria printed under one serial are numbered sequentially (e.g. C1–C6) for reference.
          </p>
        </>
      )}

      {(personnel.roles.length > 0 || personnel.unmatched.length > 0) && (
        <Card title="Key personnel" count={personnel.roles.length || personnel.unmatched.length} sub="Roles, qualifications, experience, CV scoring, and marks">
          {personnel.roles.length > 0 && (
            <div className="table-wrap">
              <table className="grid">
                <thead>
                  <tr><th>Sl</th><th>Role</th><th>Qualification &amp; experience</th><th>CV scoring &amp; evidence</th><th className="r">Marks</th></tr>
                </thead>
                <tbody>
                  {personnel.roles.map((p) => (
                    <tr key={p.key}>
                      <td className="num strong">{p.serial}</td>
                      <td>
                        <strong>{p.role}</strong>
                        {p.group && <div className="small muted">{p.group}</div>}
                      </td>
                      <td>
                        {p.required.length > 0 ? p.required.map((q, i) => (
                          <div key={i} style={{ marginBottom: 3 }}>
                            {[q.count ? `${q.count} ×` : '', q.qualification, q.experience_years ? `${q.experience_years}+ yrs` : '', q.max_age ? `max age ${q.max_age}` : ''].filter(Boolean).join(' · ') || '—'}
                          </div>
                        )) : <span className="muted">See CV scoring details</span>}
                      </td>
                      <td className="small">
                        <div>{p.description || '—'}</div>
                        {p.slabs.length > 0 && (
                          <div className="muted" style={{ marginTop: 3 }}>
                            {p.slabs.map((s) => `${s.label}: ${fmtNum(s.marks)}`).join(' · ')}
                          </div>
                        )}
                        {p.evidence && <div className="muted" style={{ marginTop: 2 }}><strong>CV / proof:</strong> {p.evidence}</div>}
                      </td>
                      <td className="r num strong">{fmtNum(p.marks)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {personnel.unmatched.length > 0 && (
            <>
              <h4 className="sub-head">Additional personnel specified in eligibility / conditions</h4>
              <div className="table-wrap">
                <table className="grid">
                  <thead><tr><th>Role</th><th>Count</th><th>Qualification</th><th>Experience</th><th>Max age</th></tr></thead>
                  <tbody>
                    {personnel.unmatched.map((q, i) => (
                      <tr key={i}>
                        <td><strong>{q.role || '—'}</strong></td>
                        <td className="num">{q.count ?? '—'}</td>
                        <td>{q.qualification || '—'}</td>
                        <td className="num">{q.experience_years ? `${q.experience_years} years` : '—'}</td>
                        <td className="num">{q.max_age ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </Card>
      )}

      {categoryMinimums.length > 0 && <Card title="Minimum marks per category"><Value v={categoryMinimums} /></Card>}
      {qualitative.length > 0 && <Card title="Qualitative (unscored) criteria"><Value v={qualitative} /></Card>}
    </div>
  )
}
