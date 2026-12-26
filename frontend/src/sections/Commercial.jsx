import { Card, Chip, Empty, Icon, Lead, Quote, SourceChips, useAnalysis } from '../components/ui.jsx'
import TermsRead, { Against, Findings, Limits, ReadFromTender } from '../components/TermsRead.jsx'
import { suggestionOf } from '../lib/evidence.js'
import { FLAG, countFlags, fileRole, groupTerms, refOf, useCommercial } from '../lib/commercial.js'
import { formatTimestamp } from '../lib/desk.js'

function Exemption({ answer }) {
  const s = answer.verdict ? suggestionOf({ verdict: answer.verdict, personDecides: answer.person_decides }) : null
  return (
    <div className="ev-exemption">
      <p>{s && <Chip tone={s.tone}>{s.label}</Chip>} {answer.explanation} {answer.if_not}</p>
      {answer.evidence.map((e, i) => <p key={i} className="small">{e.file_name}{e.page ? `, p.${e.page}` : ''}: “{e.quote}”</p>)}
      {answer.needs_review.map((t, i) => <p key={i} className="verify-note">{t}</p>)}
    </div>
  )
}

function Term({ row, answer, byId }) {
  const beside = row.elsewhere?.rows.map((id) => byId[id]).filter(Boolean) || []
  const f = FLAG[row.flag] || FLAG.check
  return (
    <tr data-item={`ct:${row.id}`}>
      <td><strong>{row.name}</strong>{fileRole(row) && <div><Chip tone="amend">{fileRole(row)}</Chip></div>}</td>
      <td>
        <Quote text={row.text} />
        {row.reasons.map((t, i) => <p key={i} className="small">{t}</p>)}
        <Against row={row} byId={byId} />
        {beside.length > 0 && (
          <p className="verify-note">{row.elsewhere.replaced ? 'A later corrigendum also speaks about this. Read it first:' : 'Another file also speaks about this. Settle which one counts:'} <SourceChips refs={beside.map(refOf)} /></p>
        )}
        {answer && <Exemption answer={answer} />}
      </td>
      <td>{row.flag !== 'info' && <Chip tone={f.tone} icon={f.icon}>{f.label}</Chip>}{row.limit_confirmed === false && <div className="small limits-default">default, to confirm</div>}</td>
      <td><SourceChips refs={[refOf(row)]} /></td>
    </tr>
  )
}

export function CommercialTerms({ data, error, checking, checkExemption }) {
  const terms = data?.terms || []
  const n = countFlags(terms)
  const answers = Object.fromEntries((data?.exemption?.answers || []).map((a) => [a.id, a]))
  const byId = Object.fromEntries(terms.map((t) => [t.id, t]))
  const silent = data?.silent
  return (
    <TermsRead data={data} error={error}>
      <p>
        <strong>{n.outside}</strong> outside VGIL&rsquo;s limits, <strong>{n.check}</strong> for a person to compare, <strong>{n.inside}</strong> inside.
        {data?.profile.unconfirmed > 0 && <> {data.profile.unconfirmed} limits are defaults, to confirm.</>}
      </p>
      <Limits limits={data?.profile.limits} />
      {(data?.profile.problems || []).map((p, i) => <p key={i} className="verify-note">{p}</p>)}
      {silent?.topics.length > 0 && (
        <p className="verify-note"><Icon name="info" size={13} /> Not found in the tender: {silent.topics.join(', ')}. {silent.all_pages_read ? 'Consider asking the buyer.' : 'Not everything was read, so look yourself first.'}</p>
      )}
      {data?.term_findings?.length > 0 && <Card title="Look at these first" count={data.term_findings.length}><Findings list={data.term_findings} byId={byId} /></Card>}
      {terms.length === 0 && <Empty>No contract terms were found.</Empty>}
      {groupTerms(terms).map((g) => (
        <Card key={g.key} title={g.label} count={g.rows.length}
          actions={g.key === 'bid' && data.can_check_exemption && (
            <button type="button" className="btn small" onClick={checkExemption} disabled={checking}><Icon name="search" size={14} />{checking ? 'Checking…' : 'Check the exemption in PMS'}</button>
          )}
          sub={g.key === 'bid' && data.exemption ? `Exemption checked ${formatTimestamp(data.exemption.checked_at)}${data.exemption.by ? ` by ${data.exemption.by}` : ''}` : undefined}>
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>Term</th><th>In the tender</th><th>Against VGIL&rsquo;s limits</th><th>Source</th></tr></thead>
            <tbody>{g.rows.map((r) => <Term key={r.id} row={r} answer={answers[r.id]} byId={byId} />)}</tbody>
          </table></div>
        </Card>
      ))}
    </TermsRead>
  )
}

export default function Commercial() {
  const { jobId } = useAnalysis()
  return (
    <div className="section">
      <ReadFromTender>The contract terms as read from the tender, beside VGIL&rsquo;s limits. A flag is a reason to look, never an acceptance: a person decides on every term.</ReadFromTender>
      <Lead>The contract terms of this tender beside VGIL&rsquo;s limits. A flag is a reason to look, never an acceptance: a person decides on every term.</Lead>
      <CommercialTerms {...useCommercial(jobId)} />
    </div>
  )
}
