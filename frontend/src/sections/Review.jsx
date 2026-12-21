import { humanize, reasonLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import { useState } from 'react'
import { Card, Chip, Disclosure, Empty, Icon, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

const SECTION_LABEL = {
  eligibility: 'Eligibility',
  technical: 'Technical',
  amendments: 'Amendments',
  tender_details: 'Dates & details',
  evaluation_method: 'Evaluation method',
}

function ItemRow({ it, sectionHref }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(false)
  const shown = open || printAll
  const values = Object.entries(it.values)
  return (
    <li className={`check-row ${shown ? 'open' : ''}`}>
      <button type="button" className="check-head" aria-expanded={shown} onClick={() => setOpen(!open)}>
        <span className="check-title">{it.title || it.item}</span>
        <span className="check-area">{SECTION_LABEL[it.section] || humanize(it.section)}</span>
        <Icon name="chevron" size={16} className="check-chev" />
      </button>
      <div className="check-src">
        {it.refs?.length > 0 ? <SourceChips refs={it.refs} max={2} /> : it.page ? <span className="muted num">{it.page}</span> : null}
      </div>
      {shown && (
        <div className="check-body">
          <ul className="reasons">
            {it.reasons.map((r) => <li key={r}>{reasonLabel(r)}</li>)}
          </ul>
          {values.map(([who, v]) => (
            <div key={who} className="check-val"><span className="muted">{humanize(who)}:</span> {str(v)}</div>
          ))}
          {it.target && <a className="btn small" href={sectionHref(it.target.section, it.target.focus)}>Open this item</a>}
        </div>
      )}
    </li>
  )
}

function AmbiguityItem({ a, baseFile }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(false)
  const shown = open || printAll
  return (
    <li><div className="amb-head">
      <button type="button" className="amb-toggle" aria-expanded={shown} onClick={() => setOpen(!open)} disabled={!a.quote}>
        <span className="amb-issue">{a.issue}</span>
        {a.quote && <Icon name="chevron" size={16} className={`check-chev ${shown ? 'is-open' : ''}`} />}
      </button>
      <div className="amb-meta">
        <span className="amb-kind">
          {a.origin === 'validation' ? 'Cross-check finding' : a.confirmed_by_validation ? 'Confirmed ambiguity' : 'Possible ambiguity'}
        </span>
        <SourceChips refs={parseRef(a.page, baseFile).map((r) => ({ ...r, quote: str(a.quote) }))} />
      </div>
    </div>
      {shown && a.quote && <blockquote className="amb-quote">{a.quote}</blockquote>}
    </li>
  )
}

/** Points to check in the tender. `embedded` = shown inside the Documents tab (section heading, no lead). */
export default function Review({ embedded = false }) {
  const { view, sectionHref } = useAnalysis()
  const rv = view.review
  const baseFile = view.documents.base.length === 1 ? view.documents.base[0] : null
  const intro = 'Clauses that are unclear or conflict with each other, and extracted items worth reading on the source page before VGIL relies on them.'

  return (
    <div className="section review-section">
      {embedded ? (
        <div className="section-heading">
          <h2>Points to check in the tender</h2>
          <p>{intro}</p>
        </div>
      ) : <Lead>{intro}</Lead>}

      <Card title="Unclear or conflicting clauses" count={rv.ambiguities.length} sub="Open one to read the tender text">
        {rv.ambiguities.length === 0 ? (
          <Empty>No unclear or contradictory clauses were flagged.</Empty>
        ) : (
          <ul className="amb-list">
            {rv.ambiguities.map((a, i) => <AmbiguityItem key={i} a={a} baseFile={baseFile} />)}
          </ul>
        )}
      </Card>

      {rv.items.length > 0 && (
        <Card title="Items to read on the source page" count={rv.items.length} sub="Open one to see why, then check the linked page">
          <ul className="check-list">
            {rv.items.map((it) => <ItemRow key={it.key} it={it} sectionHref={sectionHref} />)}
          </ul>
        </Card>
      )}

      {rv.gaps.length > 0 && (
        <Card title="Possible gaps to confirm" count={rv.gaps.length} sub="Areas where the tender text may contain additional detail">
          <ul className="gap-list">
            {rv.gaps.map((g, i) => (
              <li key={i}><Chip tone="muted">{humanize(g.section)}</Chip><span>{g.text}</span></li>
            ))}
          </ul>
        </Card>
      )}

      {(rv.warnings.length > 0 || rv.notes.length > 0 || rv.droppedRows.length > 0 || Object.keys(rv.nulled).length > 0) && (
        <Card title="Automated check log" count={rv.warnings.length} sub="Detailed automated consistency notes">
          <Disclosure summary={`Show detailed check notes (${rv.warnings.length} notes)`}>
            {Object.entries(rv.warningGroups).map(([check, list]) => (
              <Disclosure
                key={check}
                summary={<><span>{humanize(check)}</span><span className="count">{list.length}</span>{list.some((w) => w.severity === 'blocking') && <Chip tone="bad">blocking</Chip>}</>}
              >
                <ul className="plain small">
                  {list.map((w, i) => (
                    <li key={i} className={w.severity === 'blocking' ? 'tone-text-bad strong' : ''}>
                      {w.row && (
                        <>
                          <a href={sectionHref(String(w.row).startsWith('TQ') ? 'technical' : view.eligibility.rows.find((r) => r.id === w.row)?.stage === 'bid' ? 'eligibility' : 'conditions', w.row)}>
                            Open item
                          </a>{' · '}
                        </>
                      )}
                      {w.message}
                    </li>
                  ))}
                </ul>
              </Disclosure>
            ))}
            {rv.notes.length > 0 && (
              <>
                <h4 className="sub-head">Adjustment notes</h4>
                <ul className="plain small">{rv.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
              </>
            )}
            {Object.keys(rv.nulled).length > 0 && (
              <>
                <h4 className="sub-head">Removed unverified fields</h4>
                <Value v={rv.nulled} />
              </>
            )}
            {rv.droppedRows.length > 0 && (
              <Disclosure summary={`Dropped duplicate / unverified rows (${rv.droppedRows.length})`}>
                <Value v={rv.droppedRows} />
              </Disclosure>
            )}
          </Disclosure>
        </Card>
      )}
    </div>
  )
}
