import { Card, Chip, Empty, Lead, Quote, SourceChips, useAnalysis } from '../components/ui.jsx'
import TermsRead, { Against, Findings, ReadFromTender } from '../components/TermsRead.jsx'
import { RULE_LABELS, fileRole, refOf, useCommercial } from '../lib/commercial.js'

export function PriceSheet({ data, error }) {
  const { view } = useAnalysis()
  const lines = data?.price_lines || []
  const rules = data?.price_rules || []
  const aside = data?.status?.price_schedule?.set_aside || []
  const byId = Object.fromEntries([...lines, ...rules].map((r) => [r.id, r]))
  return (
    <TermsRead data={data} error={error} block="price_rules">
      {view?.overview.methodLine && <p>Evaluation: <strong>{view.overview.methodLine}</strong></p>}
      <Card title="Look at these first" count={data?.findings.length || undefined}>
        {data?.findings.length ? (
          <Findings list={data.findings} byId={byId} />
        ) : <Empty>The checks found nothing. They do not see everything: read the price rules below.</Empty>}
      </Card>
      <Card title="What has to be quoted" count={lines.length || undefined} sub="The app fills in no price.">
        {lines.length === 0 ? <Empty>No price lines were read from the tender.</Empty> : (
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>No.</th><th>Item</th><th>Quantity</th><th>Unit</th><th>Source</th></tr></thead>
            <tbody>{lines.map((x) => (
              <tr key={x.id} data-item={`pl:${x.id}`}>
                <td className="num">{x.item_no}</td>
                <td>{x.section && <div className="muted small">{x.section}</div>}{x.text}{x.unread && <div className="verify-note">A figure of this line could not be confirmed: look at the page.</div>}{x.no_price_column && <div className="verify-note">Check: no price column was seen for this line.</div>}</td>
                <td className="num">{x.quantity}</td><td>{x.quantity_unit}</td>
                <td><SourceChips refs={[refOf(x)]} /></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
        {aside.length > 0 && (
          <details className="verify-note" data-aside={aside.length}>
            <summary>{aside.length === 1 ? '1 line is' : `${aside.length} lines are`} not listed here: they stand in a table of another kind, such as a parts list. Look at the pages if one of them has to be quoted.</summary>
            <ul className="plain">{aside.map((x) => <li key={x.id}>{x.text} <SourceChips refs={[refOf(x)]} /></li>)}</ul>
          </details>
        )}
      </Card>
      <Card title="Rules for the price" count={rules.length || undefined}>
        {rules.length === 0 ? <Empty>No price rules were found.</Empty> : (
          <div className="table-wrap"><table className="grid">
            <tbody>{rules.map((r) => (
              <tr key={r.id} data-item={`pr:${r.id}`}>
                <td><strong>{RULE_LABELS[r.topic] || r.topic}</strong>{fileRole(r) && <div><Chip tone="amend">{fileRole(r)}</Chip></div>}</td><td><Quote text={r.text} /><Against row={r} byId={byId} />{r.unread && <div className="verify-note">{r.cut ? 'The passage goes on after these words: read the rest on the page.' : 'Something read here could not be confirmed: look at the page.'}</div>}</td><td><SourceChips refs={[refOf(r)]} /></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
    </TermsRead>
  )
}

export default function FinancialBid() {
  const { jobId } = useAnalysis()
  return (
    <div className="section">
      <ReadFromTender>Price lines, price rules and traps as read from the tender. The app fills in no price and decides nothing: check every line against the tender and the portal&rsquo;s form.</ReadFromTender>
      <Lead>What the price bid must contain, and where the price rules contradict themselves or are easy to get wrong. The portal&rsquo;s own form is the one to fill in.</Lead>
      <PriceSheet {...useCommercial(jobId)} />
    </div>
  )
}
