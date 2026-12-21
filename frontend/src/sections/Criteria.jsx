import { Fragment, useEffect, useMemo, useState } from 'react'
import { CATEGORY_GROUPS, humanize, stageLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import {
  AmendedChip, Chip, ConfidenceMark, Disclosure, Empty, EvidenceLine, Icon, Quote, ReasonList, SourceButton, useAnalysis, Value,
} from '../components/ui.jsx'

function Detail({ row }) {
  return (
    <div className="detail-grid">
      <div className="detail-main">
        {row.requirementBefore && row.requirementBefore !== row.requirement ? (
          <div className="amend-compare">
            <div><span className="label">Original</span><p className="struck">{row.requirementBefore}</p></div>
            <div><span className="label current">Current{row.amendedBy ? ` · ${row.amendedBy}` : ''}</span><p>{row.requirement}</p></div>
          </div>
        ) : (
          <div><span className="label">Requirement</span><p className="prose">{row.requirement || '—'}</p></div>
        )}
        {row.amendmentText && row.amendmentText !== row.requirement && (
          <div><span className="label">Amendment text</span><p className="prose">{row.amendmentText}</p></div>
        )}
        {row.parts.length > 0 && (
          <div>
            <span className="label">Parts of this requirement ({row.parts.length})</span>
            <ol className="parts">
              {row.parts.map((p, i) => (
                <li key={i}>
                  {(p.rfp_sl_no || p.title) && <strong>{[p.rfp_sl_no, p.title].filter(Boolean).join(' · ')}</strong>}
                  <span>{p.requirement || '—'}</span>
                  {p.rfp_page && <SourceButton refs={parseRef(p.rfp_page).map((r) => ({ ...r, quote: str(p.requirement) }))} />}
                </li>
              ))}
            </ol>
          </div>
        )}
        {(row.rule || row.derived.length > 0 || row.formula || row.counting || row.updation) && (
          <dl className="kv-inline">
            {row.rule && <div><dt>Threshold</dt><dd className="num">{row.rule}</dd></div>}
            {row.derived.map((d, i) => (
              <div key={i}><dt>Derived value{d.lot ? ` (lot ${d.lot})` : ''}</dt><dd><span className="num">{d.text}</span> <span className="muted">from “{d.rule}”{d.formula ? ` = ${d.formula}` : ''}</span></dd></div>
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
        <div><span className="label">Evidence to submit</span><p>{row.evidence || <span className="muted">Not stated</span>}</p></div>
        <div>
          <span className="label">Source</span>
          <Quote text={row.quote} byModel={row.quoteByModel} />
          <SourceButton refs={row.refs} />
          <EvidenceLine status={row.evidenceStatus} verification={row.verification} cited={row.pageCitedByModel} />
        </div>
        <div>
          <span className="label">Check</span>
          <ConfidenceMark confidence={row.confidence} />
          <ReasonList reasons={row.confidence.reasons} />
        </div>
        {row.clauseText && <Disclosure summary="Full clause text from the tender"><pre className="clause">{row.clauseText}</pre></Disclosure>}
      </div>
    </div>
  )
}

function Row({ row, open, onToggle, focused, showStage }) {
  return (
    <Fragment>
      <tr id={`item-${row.id}`} data-item={`pq:${row.id}`}
        className={`crit-row ${open ? 'open' : ''} ${focused ? 'focused' : ''} ${row.inactive ? 'inactive' : ''} ${row.confidence.status === 'review' ? 'is-review' : ''}`}
        onClick={onToggle}>
        <td className="c-toggle"><button type="button" className="row-toggle" aria-expanded={open} aria-label={`Details of ${row.id}`}
          onClick={(e) => { e.stopPropagation(); onToggle() }}><Icon name="chevron" size={14} className="rot" /></button></td>
        <td className="c-sl num">{row.serial || '—'}<span className="row-id">{row.id}</span></td>
        <td className="c-req">
          <div className="req-title">
            <strong>{row.title || row.id}</strong>
            {row.inactive && <Chip tone="muted">{humanize(row.status)}</Chip>}
            {(row.subject || row.amendedBy) && <AmendedChip subject={row.subject} compact />}
          </div>
          <p className="clamp">{row.requirement}</p>
          {row.appliesTo.length > 0 && <p className="small muted">Applies to: {row.appliesTo.map(humanize).join(', ')}</p>}
        </td>
        <td className="c-threshold num">
          {row.rule || row.derived[0]?.text || (row.figures.length > 0
            ? <span className="figures" title="Figures printed in the requirement">{row.figures.map((f) => <span key={f} className="tag">{f}</span>)}</span>
            : <span className="muted">—</span>)}
        </td>
        <td className="c-evidence"><p className="clamp small">{row.evidence || <span className="muted">—</span>}</p></td>
        {showStage && <td className="c-stage"><Chip tone={row.stage === 'bid' ? 'accent' : 'neutral'}>{stageLabel(row.stage)}</Chip></td>}
        <td className="c-src"><SourceButton refs={row.refs} compact /></td>
        <td className="c-check"><ConfidenceMark confidence={row.confidence} compact /></td>
      </tr>
      {open && (
        <tr className="detail-row"><td colSpan={showStage ? 8 : 7}><Detail row={row} /></td></tr>
      )}
    </Fragment>
  )
}

export function CriteriaTable({ rows, grouped = true, showStage = true, emptyText = 'No requirements in this view.' }) {
  const { focus, printAll } = useAnalysis()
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
  return (
    <div className="criteria">
      <div className="table-tools">
        <span className="muted small">{rows.length} {rows.length === 1 ? 'requirement' : 'requirements'} · click a row for the full text, source and checks</span>
        <span className="spacer" />
        <button type="button" className="btn small ghost" onClick={expandAll}>Expand all</button>
        <button type="button" className="btn small ghost" onClick={collapseAll}>Collapse all</button>
      </div>
      <div className="table-wrap">
        <table className="crit-table">
          <colgroup>
            <col className="w-toggle" /><col className="w-sl" /><col /><col className="w-threshold" /><col className="w-evidence" />
            {showStage && <col className="w-stage" />}<col className="w-src" /><col className="w-check" />
          </colgroup>
          <thead>
            <tr><th /><th>Sl</th><th>Requirement</th><th>Threshold</th><th>Evidence to submit</th>{showStage && <th>Stage</th>}<th>Source</th><th>Check</th></tr>
          </thead>
          {groups.map((g) => (
            <tbody key={g.key}>
              {g.label && (
                <tr className="group-row"><td colSpan={showStage ? 8 : 7}>
                  <span>{g.label}</span><span className="count">{g.rows.length}</span>
                  {g.rows.some((r) => r.confidence.status === 'review') && <Chip tone="warn" icon="flag">{g.rows.filter((r) => r.confidence.status === 'review').length} to review</Chip>}
                </td></tr>
              )}
              {g.rows.map((row) => (
                <Row key={row.id} row={row} open={open.has(row.id) || printAll} focused={focus === row.id} showStage={showStage}
                  onToggle={() => toggle(row.id)} />
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </div>
  )
}
