import { humanize, reasonLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import { Chip, Disclosure, Empty, Icon, Panel, SectionHead, SourceButton, useAnalysis, Value } from '../components/ui.jsx'

const SECTION_LABEL = { eligibility: 'Eligibility', technical: 'Technical', amendments: 'Amendments',
  tender_details: 'Tender details', evaluation_method: 'Evaluation method' }

export default function Review() {
  const { view, sectionHref } = useAnalysis()
  const rv = view.review
  const baseFile = view.documents.base.length === 1 ? view.documents.base[0] : null
  return (
    <div className="section">
      <SectionHead icon="flag" title="Ambiguities & review items"
        subtitle="Everything a person should check before relying on the analysis: items code could not verify, contradictory wording in the tender, possible gaps, and validation notes." />

      <div className="glance-row">
        <div className="glance"><span className={`glance-num ${rv.count ? 'warn' : ''}`}>{rv.count}</span><span>items to review</span></div>
        <div className="glance"><span className="glance-num">{rv.total.verified}</span><span>items verified</span></div>
        <div className="glance"><span className="glance-num">{rv.ambiguities.length}</span><span>ambiguities in the tender</span></div>
        <div className="glance"><span className="glance-num">{rv.gaps.length}</span><span>possible gaps</span></div>
        <div className="glance"><span className="glance-num">{rv.warnings.length}</span><span>validation notes</span></div>
      </div>

      <Panel title="Items to review" count={rv.items.length}>
        {rv.items.length === 0 ? <Empty icon="check">Nothing needs review: every item was verified against the tender's text.</Empty> : (
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>Section</th><th>Item</th><th>Why</th><th>Page</th></tr></thead>
            <tbody>{rv.items.map((it) => (
              <tr key={it.key} className="is-review">
                <td><Chip tone="neutral">{SECTION_LABEL[it.section] || humanize(it.section)}</Chip></td>
                <td>{it.target ? <a href={sectionHref(it.target.section, it.target.focus)}>{it.item}</a> : it.item}</td>
                <td><ul className="reasons">{it.reasons.map((r) => <li key={r}><Icon name="flag" size={12} />{reasonLabel(r)}</li>)}</ul>
                  {Object.entries(it.values).map(([who, v]) => <div key={who} className="small muted">{who}: {str(v)}</div>)}</td>
                <td className="num">{it.page || '—'}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
        {rv.topReasons.length > 0 && (
          <p className="small muted">Most common reasons: {rv.topReasons.map((t) => `${reasonLabel(Array.isArray(t) ? t[0] : t)} (${Array.isArray(t) ? t[1] : ''})`).join(' · ')}</p>
        )}
      </Panel>

      <Panel title="Ambiguities in the tender" count={rv.ambiguities.length}>
        {rv.ambiguities.length === 0 ? <Empty>No contradictory or unclear wording was recorded.</Empty> : (
          <ul className="amb-list">{rv.ambiguities.map((a, i) => (
            <li key={i}>
              <div className="amb-head">
                <SourceButton refs={parseRef(a.page, baseFile).map((r) => ({ ...r, quote: str(a.quote) }))} />
                <Chip tone={a.origin === 'validation' ? 'accent' : 'neutral'}>{a.origin === 'validation' ? 'Found by validation' : a.confirmed_by_validation ? 'Model, confirmed by validation' : 'Noted by the model'}</Chip>
              </div>
              {a.quote && <blockquote>{a.quote}</blockquote>}
              <p>{a.issue}</p>
            </li>
          ))}</ul>
        )}
      </Panel>

      {rv.gaps.length > 0 && (
        <Panel title="Possible gaps" count={rv.gaps.length}>
          <p className="small muted">Places where the tender's own text suggests something more than the rubric holds. Check these in the source.</p>
          <ul className="gap-list">{rv.gaps.map((g, i) => <li key={i}><Chip tone="warn">{humanize(g.section)}</Chip>{g.text}</li>)}</ul>
        </Panel>
      )}

      <Panel title="Validation notes" count={rv.warnings.length}>
        {rv.warnings.length === 0 ? <Empty>No validation notes.</Empty> : Object.entries(rv.warningGroups).map(([check, list]) => (
          <Disclosure key={check} summary={<><span>{humanize(check)}</span><span className="count">{list.length}</span>
            {list.some((w) => w.severity === 'blocking') && <Chip tone="danger">blocking</Chip>}</>}>
            <ul className="warn-list">{list.map((w, i) => (
              <li key={i} className={w.severity === 'blocking' ? 'blocking' : ''}>
                {w.row && <a href={sectionHref(String(w.row).startsWith('TQ') ? 'technical' : view.eligibility.rows.find((r) => r.id === w.row)?.stage === 'bid' ? 'eligibility' : 'conditions', w.row)} className="row-link">{w.row}</a>}
                <span>{w.message}</span>{w.severity && w.severity !== 'warning' && <Chip tone="muted">{w.severity}</Chip>}
              </li>
            ))}</ul>
          </Disclosure>
        ))}
      </Panel>

      {(rv.notes.length > 0 || rv.droppedRows.length > 0 || Object.keys(rv.nulled).length > 0 || Object.keys(rv.corrections).length > 0) && (
        <Panel title="How the extraction was corrected">
          {Object.keys(rv.corrections).length > 0 && (
            <div className="inline-list">{Object.entries(rv.corrections).filter(([, v]) => v).map(([k, v]) => <span key={k} className="tag">{humanize(k)}: {v}</span>)}</div>
          )}
          {rv.notes.length > 0 && <><h4 className="sub-head">Normalisation notes</h4><ul className="plain">{rv.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></>}
          {Object.keys(rv.nulled).length > 0 && <><h4 className="sub-head">Values removed (not found on any page)</h4><Value v={rv.nulled} /></>}
          {rv.droppedRows.length > 0 && <Disclosure summary={`Rows dropped by validation (${rv.droppedRows.length})`}><Value v={rv.droppedRows} /></Disclosure>}
        </Panel>
      )}
    </div>
  )
}
