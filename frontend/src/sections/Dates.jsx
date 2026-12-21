import { useEffect } from 'react'
import { countdown, humanize } from '../lib/format.js'
import { AmendedChip, Card, CheckFlag, Chip, Empty, Icon, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

function Amount({ f }) {
  if (f.display) return <span className="num strong">{f.display}</span>
  if (typeof f.value === 'object' && f.value !== null) return <Value v={f.value} />
  return <><span className="num strong">{String(f.value)}</span>{f.hint && <span className="hint"> ≈ {f.hint}</span>}</>
}

export default function Dates() {
  const { view, focus } = useAnalysis()
  useEffect(() => {
    if (!focus) return
    const t = window.setTimeout(() => document.getElementById(`item-${focus}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 60)
    return () => window.clearTimeout(t)
  }, [focus])

  const { dates, timeline, fees, securities, submission, otherDated } = view
  const dateWarnings = dates.filter((d) => d.warning)

  return (
    <div className="section">
      <Lead>Current deadlines (incorporating amendments), EMD, tender fees, bid validity, and submission rules.</Lead>

      {dateWarnings.map((d) => (
        <div key={d.key} className="banner warn">
          <Icon name="alert" size={16} />
          <span><strong>Date inconsistency — {d.label}:</strong> {d.warning}</span>
        </div>
      ))}

      <div className="two-col wide-left">
        <Card title="Important dates">
          {dates.length === 0 && otherDated.length === 0 ? <Empty>No dates were extracted.</Empty> : (
            <div className="table-wrap">
              <table className="grid">
                <thead>
                  <tr><th>Event</th><th>Current date</th><th>Source</th></tr>
                </thead>
                <tbody>
                  {dates.map((d) => {
                    const cd = d.key === 'final_submission_date' && d.value ? countdown(d.value) : null
                    return (
                      <tr key={d.key} id={`item-${d.key}`} className={`${focus === d.key || focus === d.originalKey ? 'focused' : ''} ${d.warning || d.confidence?.status === 'review' ? 'is-review' : ''}`}>
                        <td><strong>{d.label}</strong></td>
                        <td>
                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                            {d.value ? <span className="num strong">{d.value}</span>
                              : d.display ? <span className="tone-text-warn strong">{d.display}</span>
                                : <span className="muted">Not stated</span>}
                            {cd && <Chip tone={cd.tone} icon="clock">{cd.text}</Chip>}
                            {d.subject && <AmendedChip subject={d.subject} />}
                            {d.confidence?.status === 'review' && <CheckFlag confidence={d.confidence} inline />}
                          </div>
                          {d.amended && (
                            <div className="was-line">Original: <span className="struck">{d.original}</span></div>
                          )}
                          {d.warning && (
                            <div className="small tone-text-warn" style={{ marginTop: 4 }}>{d.warning}</div>
                          )}
                          {d.detail && typeof d.detail === 'object' && Object.keys(d.detail).filter((k) => k !== 'date' && k !== 'deadline').some((k) => d.detail[k]) && (
                            <div className="small muted" style={{ marginTop: 3 }}>
                              {Object.entries(d.detail).filter(([k, v]) => k !== 'date' && k !== 'deadline' && v !== null && v !== '')
                                .map(([k, v]) => `${humanize(k)}: ${typeof v === 'boolean' ? (v ? 'yes' : 'no') : v}`).join(' · ')}
                            </div>
                          )}
                        </td>
                        <td><SourceChips refs={d.sources} /></td>
                      </tr>
                    )
                  })}
                  {otherDated.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <strong>{s.title}</strong>
                        {s.clause && s.clause !== s.title && <div className="small muted">{s.clause}</div>}
                      </td>
                      <td>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                          <span className="num strong">{s.current}</span>
                          <AmendedChip subject={s.id} />
                        </div>
                        {s.original && <div className="was-line">Original: <span className="struck">{s.original}</span></div>}
                      </td>
                      <td>—</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="Timeline">
          {timeline.length === 0 ? <Empty>No dated events to place on a timeline.</Empty> : (
            <ol className="timeline">
              {timeline.map((t) => (
                <li key={t.key} className={t.amended ? 'amended' : ''}>
                  <span className="tl-dot" />
                  <span className="tl-date num">{t.value}</span>
                  <span className="tl-label">
                    {t.label}
                    {t.amended && <Chip tone="amend">Amended</Chip>}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </Card>
      </div>

      <Card title="Fees, securities & bid validity">
        {fees.length === 0 ? <Empty>No fees or securities were extracted.</Empty> : (
          <div className="table-wrap">
            <table className="grid">
              <thead>
                <tr><th>Item</th><th>Amount / value</th><th>Source</th></tr>
              </thead>
              <tbody>
                {fees.map((f) => (
                  <tr key={f.key} id={`item-${f.key}`} className={`${focus === f.key ? 'focused' : ''} ${f.note || f.confidence?.status === 'review' ? 'is-review' : ''}`}>
                    <td><strong>{f.label}</strong></td>
                    <td>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                        <Amount f={f} />
                        {f.subject && <AmendedChip subject={f.subject} />}
                        {f.possibleDuplicate && <Chip tone="warn" icon="alert">Possible duplicate</Chip>}
                        {f.confidence?.status === 'review' && <CheckFlag confidence={f.confidence} inline />}
                      </div>
                      {f.note && <div className="small tone-text-warn" style={{ marginTop: 4 }}>{f.note}</div>}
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
                      {f.sources?.length > 0 && <div style={{ marginTop: 4 }}><SourceChips refs={f.sources} /></div>}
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
                      {f.confidence?.status === 'review' && <div style={{ marginTop: 4 }}><CheckFlag confidence={f.confidence} inline /></div>}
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
