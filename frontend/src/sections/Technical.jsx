import { Fragment, useEffect, useMemo, useState } from 'react'
import { fmtNum, humanize, MODES, num } from '../lib/format.js'
import { walk } from '../lib/tqTree.js'
import {
  AmendedChip, Chip, ConfidenceMark, Disclosure, Empty, EvidenceLine, Icon, Panel, Quote, ReasonList, SectionHead,
  SourceButton, useAnalysis, Value,
} from '../components/ui.jsx'

function slabRange(s) {
  const lo = num(s.min)
  const hi = num(s.max)
  if (lo === null && hi === null) return ''
  if (lo !== null && hi !== null) return `${fmtNum(lo)} – ${fmtNum(hi)}`
  return lo !== null ? `≥ ${fmtNum(lo)}` : `≤ ${fmtNum(hi)}`
}

function LeafDetail({ node }) {
  const d = node.detail
  if (!d) return null
  return (
    <div className="detail-grid">
      <div className="detail-main">
        {d.requirementBefore && <div className="amend-compare">
          <div><span className="label">Original</span><p className="struck">{d.requirementBefore}</p></div>
          <div><span className="label current">Current</span><p>{d.description}</p></div>
        </div>}
        {!d.requirementBefore && <div><span className="label">How it is scored</span><p className="prose">{d.description || '—'}</p></div>}
        {d.amendmentText && <div><span className="label">Amendment text</span><p className="prose">{d.amendmentText}</p></div>}
        {d.slabs.length > 0 && (
          <div>
            <span className="label">Scoring slabs</span>
            <table className="mini slabs">
              <thead><tr><th>Slab</th><th>Range</th><th className="r">Marks</th></tr></thead>
              <tbody>{d.slabs.map((s, i) => (
                <tr key={i}><td>{s.label || '—'}</td><td className="num">{slabRange(s) || <span className="muted">—</span>}</td><td className="r num strong">{fmtNum(s.marks)}</td></tr>
              ))}</tbody>
            </table>
          </div>
        )}
        {d.perUnit && (
          <p className="per-unit"><Icon name="info" size={13} />{fmtNum(d.perUnit.marks)} marks per {d.perUnit.unit || 'unit'}
            {d.perUnit.cap !== null && `, up to ${fmtNum(d.perUnit.cap)}`}</p>
        )}
        {node.pipelineWarning && <p className="notice"><Icon name="alert" size={13} />Validation: {node.pipelineWarning}</p>}
        {d.extra.length > 0 && <dl className="kv-inline">{d.extra.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>}
      </div>
      <div className="detail-side">
        <div><span className="label">Evidence to submit</span><p>{d.evidence || <span className="muted">Not stated</span>}</p></div>
        <div><span className="label">Source</span><Quote text={d.quote} byModel={d.quoteByModel} /><SourceButton refs={d.refs} />
          <EvidenceLine status={d.evidenceStatus} verification={d.verification} cited={d.pageCitedByModel} /></div>
        <div><span className="label">Check</span><ConfidenceMark confidence={d.confidence} /><ReasonList reasons={d.confidence.reasons} /></div>
        {d.clauseText && <Disclosure summary="Full clause text from the tender"><pre className="clause">{d.clauseText}</pre></Disclosure>}
      </div>
    </div>
  )
}

function ModeChip({ mode }) {
  if (!mode) return <span className="muted">—</span>
  const m = MODES[mode]
  return <Chip tone="neutral" title={m?.title}>{m?.label || humanize(mode)}</Chip>
}

function NodeRows({ node, depth, open, toggle, focus }) {
  const isOpen = open.has(node.key)
  const d = node.detail
  const hasKids = node.children.length > 0
  const expandable = hasKids || Boolean(d)
  return (
    <Fragment>
      <tr id={node.id ? `item-${node.id}` : undefined} data-item={node.id && node.row ? `tq:${node.id}` : undefined}
        className={`tq-row depth-${Math.min(depth, 3)} ${hasKids ? 'is-group' : ''} ${isOpen ? 'open' : ''} ${focus && node.rowIds.includes(focus) && node.id === focus ? 'focused' : ''} ${d?.confidence.status === 'review' ? 'is-review' : ''}`}
        onClick={() => expandable && toggle(node.key)}>
        <td className="c-sl num" style={{ paddingLeft: `${8 + depth * 18}px` }}>
          {expandable && <Icon name="chevron" size={14} className="rot" />}{node.serial || '—'}
        </td>
        <td className="c-crit">
          <div className="req-title">
            <strong>{node.title}</strong>
            {node.qualitative && <Chip tone="muted">Unscored</Chip>}
            {d?.subject && <AmendedChip subject={d.subject} compact />}
            {node.mismatch && <Chip tone="warn" icon="alert" title="The marks of the sub-criteria do not add up to this criterion's marks">
              sub-criteria add up to {fmtNum(node.mismatch.childSum)}</Chip>}
            {!node.mismatch && node.pipelineWarning && hasKids && <Chip tone="warn" icon="alert">{node.pipelineWarning}</Chip>}
          </div>
          {hasKids && <p className="small muted">{node.children.length} sub-criteria{node.row?.is_group ? ' · marks carried by the sub-criteria' : ''}{node.id ? ` · ${node.id}` : ''}</p>}
          {!hasKids && d?.description && <p className="clamp small">{d.description}</p>}
          {!hasKids && node.id && <span className="row-id">{node.id}</span>}
        </td>
        <td className="c-mode">{hasKids ? '' : <ModeChip mode={d?.mode} />}</td>
        <td className="c-slabs num">{!hasKids && d ? (d.slabs.length ? `${d.slabs.length} ${d.slabs.length === 1 ? 'slab' : 'slabs'}` : d.perUnit ? `${fmtNum(d.perUnit.marks)}/${d.perUnit.unit || 'unit'}` : '—') : ''}</td>
        <td className="c-marks num">
          <span className={`marks ${hasKids ? 'marks-group' : ''}`}>{node.qualitative ? '—' : fmtNum(node.effective)}</span>
          {hasKids && node.stated === null && <span className="small muted"> Σ</span>}
        </td>
        <td className="c-src">{d ? <SourceButton refs={d.refs} compact /> : null}</td>
        <td className="c-check">{d ? <ConfidenceMark confidence={d.confidence} compact /> : null}</td>
      </tr>
      {isOpen && d && (!hasKids || node.row) && (
        <tr className="detail-row"><td colSpan={7}><LeafDetail node={node} /></td></tr>
      )}
      {isOpen && node.children.map((c) => <NodeRows key={c.key} node={c} depth={depth + 1} open={open} toggle={toggle} focus={focus} />)}
    </Fragment>
  )
}

function MarksBar({ tree, total }) {
  const sum = tree.reduce((s, n) => s + (n.effective || 0), 0) || 1
  const scale = Math.max(sum, total || 0)
  return (
    <div className="marks-bar" aria-label="Share of technical marks by criterion">
      {tree.filter((n) => n.effective > 0).map((n, i) => (
        <span key={n.key} className={`seg seg-${i % 6}`} style={{ width: `${(n.effective / scale) * 100}%` }}
          title={`${n.serial} ${n.title}: ${fmtNum(n.effective)} marks`}>
          <span className="seg-label">{n.serial} · {fmtNum(n.effective)}</span>
        </span>
      ))}
    </div>
  )
}

export default function Technical() {
  const { view, focus, printAll } = useAnalysis()
  const { tree, totals, personnel, rows, categoryMinimums, qualitative } = view.technical
  const method = view.method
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

  return (
    <div className="section">
      <SectionHead icon="scale" title="Technical evaluation"
        subtitle="Criteria and sub-criteria as the tender scores them, with scoring slabs, key personnel and CV marks. Marks roll up from sub-criteria to criteria to the total." />
      {!rows ? (
        <Empty>No technical scoring in this tender{method.type ? ` (evaluation method: ${method.type})` : ''}. Bids are judged on eligibility and price.</Empty>
      ) : (
        <>
          <div className={`total-card ${totals.totalMismatch || totals.mismatches.length ? 'warn' : 'ok'}`} id="tq-total">
            <div className="total-main">
              <span className="eyebrow">Total technical marks</span>
              <span className="total-num num">{fmtNum(totals.computed)}{totals.stated !== null && <span className="of"> / {fmtNum(totals.stated)} stated</span>}</span>
              {totals.totalMismatch
                ? <span className="status warn"><Icon name="alert" size={14} />Criteria add up to {fmtNum(totals.computed)}, the tender states {fmtNum(totals.stated)}</span>
                : totals.stated !== null ? <span className="status ok"><Icon name="check" size={14} />Top-level criteria add up to the stated total</span>
                  : <span className="status muted">The tender's total is not stated</span>}
              {Math.abs(totals.flatSum - totals.computed) > 0.01 && (
                <span className="small muted">Adding up every row, as the validation check does, gives {fmtNum(totals.flatSum)}; here each criterion's marks count once and its sub-criteria sit inside it.</span>
              )}
              {totals.mismatches.length > 0 && (
                <span className="status warn"><Icon name="alert" size={14} />{totals.mismatches.length} {totals.mismatches.length > 1 ? 'criteria' : 'criterion'} whose sub-criteria do not add up: {totals.mismatches.map((m) => `${m.serial} (${fmtNum(m.childSum)} vs ${fmtNum(m.stated)})`).join(', ')}</span>
              )}
            </div>
            <dl className="total-facts">
              <div><dt>Minimum to qualify</dt><dd className="num">{method.min_technical_score ?? '—'}</dd></div>
              <div><dt>Weights (tech : fin)</dt><dd className="num">{weights ? `${Math.round(num(method.technical_weight) * 100)} : ${Math.round(num(method.commercial_weight) * 100)}` : '—'}</dd></div>
              <div><dt>Criteria / sub-criteria</dt><dd className="num">{totals.criteria} / {totals.leaves}</dd></div>
            </dl>
          </div>
          <MarksBar tree={tree} total={totals.stated} />
          <div className="table-tools">
            <span className="muted small">{rows} scored rows · click a criterion to open its sub-criteria and slabs</span>
            <span className="spacer" />
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set(allKeys))}>Expand all</button>
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set())}>Collapse all</button>
          </div>
          <div className="table-wrap">
            <table className="tq-table">
              <colgroup><col className="w-sl2" /><col /><col className="w-mode" /><col className="w-slabs" /><col className="w-marks" /><col className="w-src" /><col className="w-check" /></colgroup>
              <thead><tr><th>Sl</th><th>Criterion</th><th>Assessed by</th><th>Scale</th><th className="r">Marks</th><th>Source</th><th>Check</th></tr></thead>
              <tbody>
                {tree.map((n) => <NodeRows key={n.key} node={n} depth={0} open={shown} toggle={toggle} focus={focus} />)}
              </tbody>
              <tfoot><tr><td /><td><strong>Total</strong></td><td /><td /><td className="c-marks num"><strong>{fmtNum(totals.computed)}</strong>{totals.stated !== null && <span className="small muted"> / {fmtNum(totals.stated)}</span>}</td><td /><td /></tr></tfoot>
            </table>
          </div>
          <p className="legend small muted">Σ: no marks printed for the criterion itself; its marks are the sum of its sub-criteria. Assessed by: {Object.values(MODES).map((m) => `${m.label} = ${m.title.toLowerCase()}`).join('; ')}.</p>
        </>
      )}

      {(personnel.roles.length > 0 || personnel.unmatched.length > 0) && (
        <Panel title="Key personnel" count={personnel.roles.length || undefined}>
          {personnel.roles.length > 0 && (
            <div className="table-wrap"><table className="grid">
              <thead><tr><th>Sl</th><th>Role</th><th>Qualification & experience required</th><th>How the CV is scored</th><th className="r">Marks</th></tr></thead>
              <tbody>{personnel.roles.map((p) => (
                <tr key={p.key}>
                  <td className="num">{p.serial}</td>
                  <td><strong>{p.role}</strong>{p.group && <div className="small muted">{p.group}</div>}</td>
                  <td>{p.required.length ? p.required.map((q, i) => (
                    <div key={i} className="req-line">{[q.count ? `${q.count} ×` : '', q.qualification, q.experience_years ? `${q.experience_years}+ years` : '', q.max_age ? `max age ${q.max_age}` : ''].filter(Boolean).join(' · ') || '—'}
                      <span className="muted small"> ({q.rowId})</span></div>
                  )) : <span className="muted">See the CV scoring</span>}</td>
                  <td className="small">{p.description || '—'}{p.slabs.length > 0 && <div className="muted">{p.slabs.map((s) => `${s.label}: ${fmtNum(s.marks)}`).join(' · ')}</div>}
                    {p.evidence && <div className="muted">Evidence: {p.evidence}</div>}</td>
                  <td className="r num strong">{fmtNum(p.marks)}</td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
          {personnel.unmatched.length > 0 && (
            <>
              <h4 className="sub-head">Personnel required by eligibility or other conditions</h4>
              <div className="table-wrap"><table className="grid">
                <thead><tr><th>Role</th><th>Count</th><th>Qualification</th><th>Experience</th><th>Max age</th><th>From</th></tr></thead>
                <tbody>{personnel.unmatched.map((q, i) => (
                  <tr key={i}><td>{q.role || '—'}</td><td className="num">{q.count ?? '—'}</td><td>{q.qualification || '—'}</td>
                    <td className="num">{q.experience_years ? `${q.experience_years} years` : '—'}</td><td className="num">{q.max_age ?? '—'}</td><td className="small">{q.rowId}</td></tr>
                ))}</tbody>
              </table></div>
            </>
          )}
        </Panel>
      )}
      {categoryMinimums.length > 0 && <Panel title="Minimum marks per category"><Value v={categoryMinimums} /></Panel>}
      {qualitative.length > 0 && <Panel title="Qualitative (unscored) criteria"><Value v={qualitative} /></Panel>}
    </div>
  )
}
