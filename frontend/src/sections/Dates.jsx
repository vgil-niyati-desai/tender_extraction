import { useEffect, useMemo, useState } from 'react'
import { countdown, humanize } from '../lib/format.js'
import { jvVerdict } from '../lib/bid.js'
import { factShort } from '../lib/display.js'
import { AmendedChip, Card, Chip, Empty, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

function Amount({ f }) {
  const { display } = useAnalysis()
  if (typeof f.value === 'object' && f.value !== null && !f.display) return <Value v={f.value} />
  const full = String(f.display || f.value)
  const short = factShort(display, f.key, full)
  if (full.length > 60) return <span className="strong"><LongText text={full} short={short} /></span>
  // short printed amount: keep it as printed, with the plain reading (display.json short form, else the lakh/crore hint)
  const hint = short && short !== full ? short : !f.display ? f.hint : ''
  return <><span className="num strong">{full}</span>{hint && <span className="hint"> ≈ {hint}</span>}</>
}

function detailText(detail) {
  if (!detail || typeof detail !== 'object') return ''
  return Object.entries(detail).filter(([k, v]) => k !== 'date' && k !== 'deadline' && v !== null && v !== '')
    .map(([k, v]) => `${humanize(k)}: ${typeof v === 'boolean' ? (v ? 'yes' : 'no') : str(v)}`).join(' · ')
}

function str(v) {
  return typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)
}

const JV_KEYS = ['consortium_jv_allowed', 'consortium_allowed']

/**
 * A long value shows its short form (display.json) or 3 lines, with "Show more"; the full text is always one click
 * away (and in print).
 */
function LongText({ text, short = '' }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(false)
  const s = short && short !== text ? short : ''
  if (printAll || (!s && text.length <= 220)) return <span className="value-text">{text}</span>
  return (
    <span className="long-text">
      {s && !open ? <span className="value-text">{s}</span> : <span className={`value-text ${open || s ? '' : 'clamp-3'}`}>{text}</span>}
      <button type="button" className="action-link" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? 'Show less' : 'Show more'}</button>
    </span>
  )
}

function FactValue({ f }) {
  const { display } = useAnalysis()
  if (typeof f.value === 'string') return <LongText text={f.value} short={f.value.length > 60 ? factShort(display, f.key, f.value) : ''} />
  return <Value v={f.value} />
}

/** Label | value | source rows: the value column takes the width, label and source stay tight. */
function FactTable({ rows, children }) {
  return (
    <div className="table-wrap">
      <table className="grid fact-table">
        <tbody>
          {children}
          {rows.map((f) => (
            <tr key={f.key} id={`item-${f.key}`}>
              <th scope="row">{f.label}</th>
              <td className="ft-value">
                <FactValue f={f} />
                {f.subject && <> <AmendedChip subject={f.subject} /></>}
              </td>
              <td className="ft-src">{f.sources?.length > 0 ? <SourceChips refs={f.sources} /> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The single JV / consortium answer (lib/bid.js jvVerdict), with conditions or a verify note. */
function JvRow({ jv }) {
  return (
    <tr id="item-consortium">
      <th scope="row">Consortium / JV</th>
      <td className="ft-value">
        <span className={`jv-verdict jv-${jv.verdict}`}>{jv.label}</span>
        {jv.amended && <span className="jv-amended">Amended</span>}
        {jv.verdict === 'allowed' && jv.conditions && <div className="jv-conditions"><LongText text={jv.conditions} /></div>}
        {jv.verdict === 'unclear' && <p className="verify-note">{jv.reason} Check the tender (or ask the authority) before planning a joint bid.</p>}
      </td>
      <td className="ft-src">{jv.refs.length > 0 ? <SourceChips refs={jv.refs} /> : null}</td>
    </tr>
  )
}

/** Dates & fees. `embedded` = rendered under the Overview in the same tab (section heading instead of a lead). */
export default function Dates({ embedded = false }) {
  const { view, focus } = useAnalysis()
  useEffect(() => {
    if (!focus) return
    const t = window.setTimeout(() => document.getElementById(`item-${focus}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 60)
    return () => window.clearTimeout(t)
  }, [focus])

  const { dates, fees, securities, submission, otherDated } = view
  const jv = useMemo(() => jvVerdict(view), [view])
  const submissionRows = submission.filter((f) => !JV_KEYS.includes(f.key))
  const anyAmended = dates.some((d) => d.amended) || otherDated.some((s) => s.original)

  return (
    <div className="section dates-section" id="dates-fees">
      {embedded ? (
        <div className="section-heading">
          <h2>Dates &amp; fees</h2>
          <p>Every deadline as it stands now, after amendments, and what VGIL must pay or deposit to bid.</p>
        </div>
      ) : (
        <Lead>Every deadline as it stands now, after amendments, and what VGIL must pay or deposit to bid.</Lead>
      )}

      <Card title="Important dates" count={dates.length + otherDated.length}>
        {dates.length === 0 && otherDated.length === 0 ? <Empty>No dates were extracted.</Empty> : (
          <div className="table-wrap">
            <table className="grid dates-table">
              <thead>
                <tr>
                  <th>Event</th>
                  <th>Date &amp; time</th>
                  {anyAmended && <th>Original</th>}
                  <th>Source</th>
                </tr>
              </thead>
              <tbody>
                {dates.map((d) => {
                  const cd = d.key === 'final_submission_date' && d.value ? countdown(d.value) : null
                  const extra = detailText(d.detail)
                  return (
                    <tr key={d.key} id={`item-${d.key}`} className={focus === d.key || focus === d.originalKey ? 'focused' : ''}>
                      <td className="dt-event">{d.label}</td>
                      <td>
                        <div className="dt-when">
                          {d.display && d.key === 'final_bid_open_date' ? <span className="num strong">{d.display}</span>
                            : d.value ? <span className="num strong">{d.value}</span>
                              : d.original ? <span className="num strong">{d.original}</span>
                                : d.display ? <span>{d.display}</span>
                                : <span className="muted">Not stated</span>}
                          {cd && <Chip tone={cd.tone}>{cd.text}</Chip>}
                          {d.subject && <AmendedChip subject={d.subject} />}
                        </div>
                        {d.verifyNote && <p className="verify-note">{d.verifyNote}</p>}
                        {extra && <div className="dt-note">{extra}</div>}
                      </td>
                      {anyAmended && (
                        <td>{d.amended && d.original ? <span className="struck num">{d.original}</span> : <span className="faint">—</span>}</td>
                      )}
                      <td><SourceChips refs={d.sources} /></td>
                    </tr>
                  )
                })}
                {otherDated.map((s) => (
                  <tr key={s.id}>
                    <td className="dt-event">
                      {s.title}
                      {s.clause && s.clause !== s.title && <div className="dt-note">{s.clause}</div>}
                    </td>
                    <td>
                      <div className="dt-when">
                        <span className="num strong">{s.current}</span>
                        <AmendedChip subject={s.id} />
                      </div>
                    </td>
                    {anyAmended && <td>{s.original ? <span className="struck num">{s.original}</span> : <span className="faint">—</span>}</td>}
                    <td><span className="faint">—</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Fees, securities & bid validity" count={fees.length}>
        {fees.length === 0 ? <Empty>No fees or securities were extracted.</Empty> : (
          <div className="table-wrap">
            <table className="grid dates-table">
              <thead>
                <tr><th>Item</th><th>Amount / value</th><th>Source</th></tr>
              </thead>
              <tbody>
                {fees.map((f) => (
                  <tr key={f.key} id={`item-${f.key}`} className={focus === f.key ? 'focused' : ''}>
                    <td className="dt-event">{f.label}</td>
                    <td>
                      <div className="dt-when">
                        <Amount f={f} />
                        {f.subject && <AmendedChip subject={f.subject} />}
                      </div>
                      {f.note && <div className="dt-note">{f.note}</div>}
                    </td>
                    <td><SourceChips refs={f.sources} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {securities.length > 0 && (
        <Card title="Bid security & relaxations" count={securities.length}>
          <FactTable rows={securities} />
        </Card>
      )}

      <Card title="Submission & participation">
        <FactTable rows={submissionRows}>
          <JvRow jv={jv} />
        </FactTable>
      </Card>
    </div>
  )
}
