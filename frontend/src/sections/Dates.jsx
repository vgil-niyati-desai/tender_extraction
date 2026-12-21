import { useEffect } from 'react'
import { countdown, humanize } from '../lib/format.js'
import { AmendedChip, Card, Chip, Empty, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

function Amount({ f }) {
  if (f.display) return <span className="num strong">{f.display}</span>
  if (typeof f.value === 'object' && f.value !== null) return <Value v={f.value} />
  return <><span className="num strong">{String(f.value)}</span>{f.hint && <span className="hint"> ≈ {f.hint}</span>}</>
}

function detailText(detail) {
  if (!detail || typeof detail !== 'object') return ''
  return Object.entries(detail).filter(([k, v]) => k !== 'date' && k !== 'deadline' && v !== null && v !== '')
    .map(([k, v]) => `${humanize(k)}: ${typeof v === 'boolean' ? (v ? 'yes' : 'no') : str(v)}`).join(' · ')
}

function str(v) {
  return typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)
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

      {(securities.length > 0 || submission.length > 0) && (
        <div className="two-col">
          {securities.length > 0 && (
            <Card title="Bid security & relaxations">
              <dl className="kv">
                {securities.map((f) => (
                  <div key={f.key} id={`item-${f.key}`}>
                    <dt>{f.label}</dt>
                    <dd>
                      <Value v={f.value} />
                      {f.sources?.length > 0 && <div className="kv-src"><SourceChips refs={f.sources} /></div>}
                    </dd>
                  </div>
                ))}
              </dl>
            </Card>
          )}
          {submission.length > 0 && (
            <Card title="Submission & participation">
              <dl className="kv">
                {submission.map((f) => (
                  <div key={f.key} id={`item-${f.key}`}>
                    <dt>{f.label}</dt>
                    <dd>
                      <Value v={f.value} />
                      {f.sources?.length > 0 && <div className="kv-src"><SourceChips refs={f.sources} /></div>}
                    </dd>
                  </div>
                ))}
              </dl>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
