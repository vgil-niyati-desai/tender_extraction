import { Fragment, useEffect, useMemo, useState } from 'react'
import { fmtNum, humanize, MODES, num } from '../lib/format.js'
import { walk } from '../lib/tqTree.js'
import {
  AmendedChip, Card, Chip, Disclosure, Empty, Icon, Lead, Quote, SourceChips, useAnalysis, Value,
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
    <div className="score-cell" onClick={(e) => e.stopPropagation()}>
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
        {max !== null && <span className="score-max num">/ {fmtNum(max)}</span>}
      </div>
      {err && <span className="score-err">{err}</span>}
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
  const modeInfo = d.mode ? MODES[d.mode] : null
  const canNote = !printAll && deskActions && node.id && !node.qualitative && !node.children.length

  const saveNote = async () => {
    if (!deskActions || !node.id || saved?.marks === undefined || saved?.marks === null) return
    setSaving(true)
    try { await deskActions.updateScore(node.id, saved.marks, note.trim()) } finally { setSaving(false) }
  }

  return (
    <div className="tq-detail">
      <div className="tq-detail-main">
        {node.children.length > 0 && d.description && (
          <div><span className="tq-label">How it is scored</span><p className="tq-prose">{d.description}</p></div>
        )}
        {d.amendmentText && d.amendmentText !== d.description && (
          <div><span className="tq-label">Amendment wording</span><p className="tq-prose">{d.amendmentText}</p></div>
        )}
        {d.requirementBefore && (
          <div className="tq-before">
            <span className="tq-label">Original wording, before the amendment</span>
            <p className="tq-prose">{d.requirementBefore}</p>
          </div>
        )}
        {d.slabs.length > 0 && (
          <div>
            <span className="tq-label">Scoring slabs</span>
            <table className="tq-slabs">
              <thead><tr><th>Slab</th><th>Range</th><th className="r">Marks</th></tr></thead>
              <tbody>
                {d.slabs.map((s, i) => (
                  <tr key={i}>
                    <td>{s.label || '—'}</td>
                    <td className="num">{slabRange(s) || '—'}</td>
                    <td className="r num strong">{fmtNum(s.marks)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {d.perUnit && (
          <p className="tq-prose">
            {fmtNum(d.perUnit.marks)} marks per {d.perUnit.unit || 'unit'}
            {d.perUnit.cap !== null && `, capped at ${fmtNum(d.perUnit.cap)} marks`}
          </p>
        )}
        {d.extra.length > 0 && (
          <dl className="kv-inline">{d.extra.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        )}
        {d.clauseText && (
          <Disclosure summary="Full clause text from the tender">
            <pre className="clause">{d.clauseText}</pre>
          </Disclosure>
        )}
      </div>

      <div className="tq-detail-side">
        {modeInfo && (
          <div><span className="tq-label">Assessed by</span><p title={modeInfo.title}>{modeInfo.title}</p></div>
        )}
        <div>
          <span className="tq-label">Evidence to submit</span>
          <p>{d.evidence || '—'}</p>
        </div>
        <div>
          <span className="tq-label">Source in tender</span>
          <div className="tq-src">
            <SourceChips refs={d.refs} />
            <Quote text={d.quote} />
          </div>
        </div>
        {canNote && (
          <div className="tq-note" onClick={(e) => e.stopPropagation()}>
            <label className="tq-label" htmlFor={`note-${node.id}`}>Note on our self-score</label>
            <div className="tq-note-row">
              <input
                id={`note-${node.id}`}
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={saved ? 'Why we expect these marks' : 'Enter a score first'}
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
      </div>
    </div>
  )
}

function NodeRows({ node, depth, open, toggle, focus, showSelf }) {
  const { desk } = useAnalysis()
  const isOpen = open.has(node.key)
  const d = node.detail
  const hasKids = node.children.length > 0
  const hasDetail = Boolean(d) && (!hasKids || Boolean(node.row))
  const expandable = hasKids || hasDetail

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
  const cols = showSelf ? 5 : 4

  return (
    <Fragment>
      <tr
        id={node.id ? `item-${node.id}` : undefined}
        data-item={node.id && node.row ? `tq:${node.id}` : undefined}
        className={`tq-row depth-${Math.min(depth, 3)} ${hasKids ? 'is-group' : ''} ${isOpen ? 'open' : ''} ${expandable ? 'is-expandable' : ''} ${focus && node.id === focus ? 'focused' : ''}`}
        onClick={() => expandable && toggle(node.key)}
      >
        <td className="tq-code" title={node.serial || undefined} style={{ paddingLeft: `${16 + depth * 16}px` }}>{node.serial || '—'}</td>
        <td className="tq-main" style={{ paddingLeft: `${16 + depth * 10}px` }}>
          <div className="tq-title">
            <span>{node.title}</span>
            {d?.subject && <AmendedChip subject={d.subject} by={d.amendedBy} />}
            {!d?.subject && node.qualitative && <Chip tone="muted">Unscored</Chip>}
          </div>
          {!hasKids && d?.description && <p className="tq-desc">{d.description}</p>}
          {hasKids && <p className="tq-meta">{node.children.length} sub-criteria</p>}
        </td>
        <td className="tq-marks num">{node.qualitative ? '—' : fmtNum(node.effective)}</td>
        {showSelf && (
          <td className="tq-self num">
            {hasKids
              ? (groupSelf !== null ? <span className="strong">{fmtNum(groupSelf)}</span> : <span className="muted">—</span>)
              : <SelfScoreInput node={node} />}
          </td>
        )}
        <td className="tq-chev">{expandable && <Icon name="chevron" size={16} className="rot" />}</td>
      </tr>
      {isOpen && hasDetail && (
        <tr className="tq-detail-row"><td colSpan={cols}><LeafDetail node={node} /></td></tr>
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
          className={`seg seg-${i % 2}`}
          style={{ width: `${(n.effective / scale) * 100}%` }}
          title={`${n.serial} ${n.title}: ${fmtNum(n.effective)} marks`}
        />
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
  const tw = num(method.technical_weight)
  const cw = num(method.commercial_weight)
  const weights = tw !== null && cw !== null
  const minTech = num(method.min_technical_score)
  const techSelf = readiness?.technical
  const total = totals.stated ?? totals.computed
  const methodText = [method.type, weights ? `technical ${Math.round(tw * 100)}% : financial ${Math.round(cw * 100)}%` : ''].filter(Boolean).join(' · ')

  const lead = rows
    ? `The tender gives ${fmtNum(total)} technical marks across ${totals.criteria} ${totals.criteria === 1 ? 'criterion' : 'criteria'}`
      + (minTech !== null ? `, and a bidder needs at least ${fmtNum(minTech)} to qualify` : '')
      + (weights ? `. The technical score counts for ${Math.round(tw * 100)}% of the final score` : '')
      + '. VGIL can optionally enter its own expected marks against each item.'
    : 'This tender has no technical marks table.'

  const addUp = []
  if (totals.totalMismatch) addUp.push(`The criteria add up to ${fmtNum(totals.computed)}, while the tender states ${fmtNum(totals.stated)}.`)
  if (totals.mismatches.length) addUp.push(`Sub-criteria marks differ from the stated criterion marks for ${totals.mismatches.map((m) => `${m.serial} (${fmtNum(m.childSum)} of ${fmtNum(m.stated)})`).join(', ')}.`)

  return (
    <div className="section">
      <Lead>{lead}</Lead>

      {!rows ? (
        <Empty>No technical scoring in this tender{method.type ? ` (${method.type})` : ''}. Bids are evaluated on eligibility and price.</Empty>
      ) : (
        <>
          <section className="card tq-summary" id="tq-total">
            <dl className="tq-facts">
              <div>
                <dt>Total marks</dt>
                <dd className="num">{fmtNum(total)}</dd>
              </div>
              <div>
                <dt>Minimum to qualify</dt>
                <dd className="num">{minTech !== null ? fmtNum(minTech) : '—'}</dd>
              </div>
              {methodText && (
                <div className="tq-fact-wide">
                  <dt>Method</dt>
                  <dd className="tq-fact-text">{methodText}</dd>
                </div>
              )}
              <div>
                <dt>VGIL self-score</dt>
                <dd className="num">
                  {techSelf?.scoredCount > 0
                    ? <span className={techSelf.meetsMin === false ? 'tone-text-bad' : ''}>{fmtNum(techSelf.selfScore)}</span>
                    : '—'}
                  <span className="tq-fact-of">{techSelf ? `${techSelf.scoredCount} of ${techSelf.leafCount} items` : ''}</span>
                </dd>
              </div>
            </dl>
            <MarksBar tree={tree} total={totals.stated} />
            {addUp.length > 0 && <p className="tq-quiet">{addUp.join(' ')}</p>}
          </section>

          <div className="tq-tools">
            <span className="tq-meta">{totals.leaves} scored items. Open a row for slabs, evidence and source pages.</span>
            <span className="spacer" />
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set(allKeys))}>Expand all</button>
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set())}>Collapse all</button>
          </div>

          <div className="table-wrap">
            <table className="tq-table">
              <colgroup>
                <col className="tq-col-code" />
                <col />
                <col className="tq-col-marks" />
                {showSelf && <col className="tq-col-self" />}
                <col className="tq-col-chev" />
              </colgroup>
              <thead>
                <tr>
                  <th>Code</th>
                  <th>Criterion</th>
                  <th className="r">Marks</th>
                  {showSelf && <th className="r">Our score</th>}
                  <th aria-label="Expand" />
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
                  <td className="tq-title">Total</td>
                  <td className="tq-marks num">{fmtNum(totals.computed)}</td>
                  {showSelf && (
                    <td className="tq-self num">
                      {techSelf?.scoredCount > 0
                        ? <strong className={techSelf.meetsMin === false ? 'tone-text-bad' : ''}>{fmtNum(techSelf.selfScore)}</strong>
                        : <span className="muted">—</span>}
                    </td>
                  )}
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
        </>
      )}

      {(personnel.roles.length > 0 || personnel.unmatched.length > 0) && (
        <Card title="Key personnel" count={personnel.roles.length || personnel.unmatched.length} sub="Roles the tender asks for and the marks for their CVs">
          {personnel.roles.length > 0 && (
            <div className="table-wrap">
              <table className="grid tq-people">
                <colgroup>
                  <col className="tq-pcol-role" />
                  <col />
                  <col className="tq-pcol-cv" />
                  <col className="tq-pcol-marks" />
                </colgroup>
                <thead>
                  <tr><th>Role</th><th>Qualification &amp; experience</th><th>CV scoring</th><th className="r">Marks</th></tr>
                </thead>
                <tbody>
                  {personnel.roles.map((p) => (
                    <tr key={p.key}>
                      <td>
                        <div className="tq-title">{p.serial && <span className="tq-code tq-code-inline">{p.serial}</span>}{p.role}</div>
                        {p.group && <div className="tq-meta">{p.group}</div>}
                      </td>
                      <td>
                        {p.required.length > 0 ? p.required.map((q, i) => (
                          <div key={i} className="tq-req">
                            {[q.count ? `${q.count} ×` : '', q.qualification, q.experience_years ? `${q.experience_years}+ yrs` : '', q.max_age ? `max age ${q.max_age}` : ''].filter(Boolean).join(' · ') || '—'}
                          </div>
                        )) : '—'}
                      </td>
                      <td className="tq-cv">
                        <div>{p.description || '—'}</div>
                        {p.slabs.length > 0 && (
                          <div className="tq-meta">{p.slabs.map((s) => `${s.label}: ${fmtNum(s.marks)}`).join(' · ')}</div>
                        )}
                        {p.evidence && <div className="tq-meta">CV / proof: {p.evidence}</div>}
                      </td>
                      <td className="r tq-marks num">{fmtNum(p.marks)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {personnel.unmatched.length > 0 && (
            <>
              <h4 className="sub-head">Other personnel named in eligibility or conditions</h4>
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
