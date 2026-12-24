// Shared by "Commercial terms" and "Financial bid": what could not be read, said before anything else on the page.
import { FINDING, gapsOf, pagesRead, refOf } from '../lib/commercial.js'
import { Chip, Empty, Icon, Quote, SourceChips } from './ui.jsx'

/** The page's content, or the reason there is none. */
export default function TermsRead({ data, error, children }) {
  if (!data) return <Empty>{error || 'Loading…'}</Empty>
  if (!data.read) return <Empty>This tender was analysed before contract and price terms were read. Analyse it again to see them.</Empty>
  const gaps = gapsOf(data.status)
  return (
    <>
      {error && <p className="verify-note" role="alert">{error}</p>}
      {gaps.length > 0 && (
        <div className="verify-note" role="status" data-gaps={gaps.length}>
          <Icon name="flag" size={14} /> <strong>Not everything was read.</strong> A term or price line may be missing here: {gaps.join('; ')}.
        </div>
      )}
      {children}
      {pagesRead(data.status) && <p className="muted small">{pagesRead(data.status)}.</p>}
    </>
  )
}

/** Contradictions and traps, each with every passage it rests on. */
export function Findings({ list, byId }) {
  return (
    <ul className="plain">
      {list.map((f, i) => (
        <li key={i} data-item={`finding:${f.topic}`}>
          <Chip tone={FINDING[f.kind]?.tone || 'warn'}>{FINDING[f.kind]?.label || f.kind}</Chip> {f.text}
          {f.rows.map((id) => byId[id]).filter(Boolean).map((r) => (
            <div key={r.id}><Quote text={r.text} label={f.governs?.includes(r.id) ? 'Governs now' : 'Text in the tender'} /><SourceChips refs={[refOf(r)]} /></div>
          ))}
        </li>
      ))}
    </ul>
  )
}

/** On a row: the other passages it stands against. */
export function Against({ row, byId }) {
  const others = (row.against?.rows || []).map((id) => byId[id]).filter(Boolean)
  if (!others.length) return null
  return (
    <p className="verify-note" data-against={row.against.kind}>
      {row.against.kind === 'conflict' ? 'The tender contradicts itself here. It says otherwise on:' : 'Another passage gives another figure. Check whether both apply:'} <SourceChips refs={others.map(refOf)} />
    </p>
  )
}
