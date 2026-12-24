import { Card, Chip, Empty, Icon, Lead, Quote, SourceChips, useAnalysis } from '../components/ui.jsx'
import TermsRead from '../components/TermsRead.jsx'
import { suggestionOf } from '../lib/evidence.js'
import { FLAG, countFlags, groupTerms, refOf, useCommercial } from '../lib/commercial.js'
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

function Term({ row, answer }) {
  const f = FLAG[row.flag] || FLAG.check
  return (
    <tr data-item={`ct:${row.id}`}>
      <td><strong>{row.name}</strong></td>
      <td>
        <Quote text={row.text} />
        {row.reasons.map((t, i) => <p key={i} className="small">{t}</p>)}
        {answer && <Exemption answer={answer} />}
      </td>
      <td>{row.flag !== 'info' && <Chip tone={f.tone} icon={f.icon}>{f.label}</Chip>}{row.limit_confirmed === false && <div className="muted small">default limit, not confirmed</div>}</td>
      <td><SourceChips refs={[refOf(row)]} /></td>
    </tr>
  )
}

export function CommercialTerms({ data, error, checking, checkExemption }) {
  const terms = data?.terms || []
  const n = countFlags(terms)
  const answers = Object.fromEntries((data?.exemption?.answers || []).map((a) => [a.id, a]))
  const silent = data?.silent
  return (
    <TermsRead data={data} error={error}>
      <p>
        <strong>{n.outside}</strong> outside VGIL&rsquo;s limits, <strong>{n.check}</strong> for a person to compare, <strong>{n.inside}</strong> inside.
        {data?.profile.unconfirmed > 0 && <> {data.profile.unconfirmed} limits are defaults that VGIL has not confirmed yet.</>}
      </p>
      {(data?.profile.problems || []).map((p, i) => <p key={i} className="verify-note">{p}</p>)}
      {silent?.topics.length > 0 && (
        <p className="verify-note"><Icon name="info" size={13} /> Not found in the tender: {silent.topics.join(', ')}. {silent.all_pages_read ? 'Consider asking the buyer.' : 'Some pages were not read, so look yourself first.'}</p>
      )}
      {terms.length === 0 && <Empty>No contract terms were found.</Empty>}
      {groupTerms(terms).map((g) => (
        <Card key={g.key} title={g.label} count={g.rows.length}
          actions={g.key === 'bid' && data.can_check_exemption && (
            <button type="button" className="btn small" onClick={checkExemption} disabled={checking}><Icon name="search" size={14} />{checking ? 'Checking…' : 'Check the exemption in PMS'}</button>
          )}
          sub={g.key === 'bid' && data.exemption ? `Exemption checked ${formatTimestamp(data.exemption.checked_at)}${data.exemption.by ? ` by ${data.exemption.by}` : ''}` : undefined}>
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>Term</th><th>In the tender</th><th>Against VGIL&rsquo;s limits</th><th>Source</th></tr></thead>
            <tbody>{g.rows.map((r) => <Term key={r.id} row={r} answer={answers[r.id]} />)}</tbody>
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
      <Lead>The contract terms of this tender beside VGIL&rsquo;s limits. A flag is a reason to look, never an acceptance: a person decides on every term.</Lead>
      <CommercialTerms {...useCommercial(jobId)} />
    </div>
  )
}
