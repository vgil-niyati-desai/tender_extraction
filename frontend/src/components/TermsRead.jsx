// Shared by "Commercial terms" and "Financial bid": what could not be read, said before anything else on the page.
import { FINDING, gapsOf, lookAt, pagesRead, refOf } from '../lib/commercial.js'
import { Chip, Empty, Icon, Quote, SourceChips } from './ui.jsx'

export const READ_LABEL = 'Read from the tender: check against the tender'

/** DECISIONS 29: commercial terms and the financial bid read and flag, they decide nothing. Said first, on both. */
export function ReadFromTender({ children }) {
  return (
    <div className="read-label" role="note" data-label="read-from-tender">
      <p className="read-label-title"><Icon name="file" size={15} />{READ_LABEL}</p>
      <p className="read-label-sub">{children}</p>
    </div>
  )
}

/** VGIL's limits the flags compare with; a default nobody has confirmed says so (all 15 at the start). */
export function Limits({ limits = [] }) {
  if (!limits.length) return null
  const open = limits.filter((x) => !x.confirmed).length
  const shown = (x) => (x.unit === 'yes/no' ? (x.value ? 'allowed' : 'not allowed') : `${x.value} ${x.unit}`)
  return (
    <details className="limits" data-limits={limits.length}>
      <summary>VGIL&rsquo;s limits used for the flags ({limits.length}{open ? `, ${open} default, to confirm` : ''})</summary>
      <ul className="plain limits-list">
        {limits.map((x) => (
          <li key={x.key} data-limit={x.key}>
            <span className="limits-name">{x.label}</span>
            <span className="limits-value num">{shown(x)}</span>
            {x.confirmed ? <Chip tone="ok">confirmed</Chip> : <Chip tone="warn">default, to confirm</Chip>}
          </li>
        ))}
      </ul>
    </details>
  )
}

/** The page's content, or the reason there is none. */
export default function TermsRead({ data, error, block = 'commercial_terms', children }) {
  if (!data) return <Empty>{error || 'Loading…'}</Empty>
  if (!data.read) return <Empty>This tender was analysed before contract and price terms were read. Analyse it again to see them.</Empty>
  const gaps = gapsOf(data.status)
  const look = lookAt(data.status?.[block])
  return (
    <>
      {error && <p className="verify-note" role="alert">{error}</p>}
      {gaps.length > 0 && (
        <div className="verify-note" role="status" data-gaps={gaps.length}>
          <Icon name="flag" size={14} /> <strong>Not everything was read.</strong> A term or price line may be missing here: {gaps.join('; ')}.
        </div>
      )}
      {children}
      {look.length > 0 && (
        <div className="verify-note" data-look={look.length}>
          <Icon name="info" size={14} /> <strong>Pages to read yourself.</strong> They speak of a subject, but nothing was taken from them:
          <ul className="plain">{look.map((x) => <li key={x.topic}>{x.name}: <SourceChips refs={x.pages} /></li>)}</ul>
        </div>
      )}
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
