import { humanize, reasonLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import { Card, Chip, Disclosure, Empty, Icon, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

const SECTION_LABEL = {
  eligibility: 'Eligibility',
  technical: 'Technical',
  amendments: 'Amendments',
  tender_details: 'Dates & details',
  evaluation_method: 'Evaluation method',
}

export default function Review() {
  const { view, sectionHref } = useAnalysis()
  const rv = view.review
  const baseFile = view.documents.base.length === 1 ? view.documents.base[0] : null

  return (
    <div className="section">
      <Lead>Items that could not be confirmed word for word against the tender text, plus ambiguities and possible gaps to verify directly on the source pages.</Lead>

      <Card title="Items to check" count={rv.items.length} sub="Verify these directly against the linked source pages">
        {rv.items.length === 0 ? (
          <Empty icon="checkCircle">Nothing flagged for manual check — every extracted item matched the tender text.</Empty>
        ) : (
          <div className="table-wrap">
            <table className="grid">
              <thead>
                <tr><th>What to check</th><th>Area</th><th>Why it needs a look</th><th>Source page</th></tr>
              </thead>
              <tbody>
                {rv.items.map((it) => (
                  <tr key={it.key} className="is-review">
                    <td>
                      {it.target
                        ? <a className="strong" href={sectionHref(it.target.section, it.target.focus)}>{it.title || it.item}</a>
                        : <strong className="strong">{it.title || it.item}</strong>}
                    </td>
                    <td><Chip tone="muted">{SECTION_LABEL[it.section] || humanize(it.section)}</Chip></td>
                    <td>
                      <ul className="reasons">
                        {it.reasons.map((r) => <li key={r}><Icon name="flag" size={12} />{reasonLabel(r)}</li>)}
                      </ul>
                      {Object.entries(it.values).map(([who, v]) => (
                        <div key={who} className="small muted" style={{ marginTop: 2 }}>{humanize(who)}: {str(v)}</div>
                      ))}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      {it.refs?.length > 0 ? <SourceChips refs={it.refs} max={2} /> : <span className="muted num">{it.page || '—'}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Ambiguities in the tender" count={rv.ambiguities.length} sub="Unclear or conflicting clauses found in the RFP package">
        {rv.ambiguities.length === 0 ? (
          <Empty>No unclear or contradictory clauses were flagged.</Empty>
        ) : (
          <ul className="amb-list">
            {rv.ambiguities.map((a, i) => (
              <li key={i}><div className="amb-head">
                <SourceChips refs={parseRef(a.page, baseFile).map((r) => ({ ...r, quote: str(a.quote) }))} />
                <Chip tone={a.origin === 'validation' ? 'info' : 'muted'}>
                  {a.origin === 'validation' ? 'Cross-check finding' : a.confirmed_by_validation ? 'Confirmed ambiguity' : 'Potential ambiguity'}
                </Chip>
              </div>
                <p className="strong">{a.issue}</p>
                {a.quote && <blockquote>{a.quote}</blockquote>}
              </li>
            ))}
          </ul>
        )}
      </Card>

      {rv.gaps.length > 0 && (
        <Card title="Possible gaps to confirm" count={rv.gaps.length} sub="Areas where the tender text may contain additional detail">
          <ul className="gap-list">
            {rv.gaps.map((g, i) => (
              <li key={i}><Chip tone="warn">{humanize(g.section)}</Chip><span>{g.text}</span></li>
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
