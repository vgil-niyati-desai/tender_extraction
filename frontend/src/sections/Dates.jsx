import { useEffect } from 'react'
import { humanize } from '../lib/format.js'
import { AmendedChip, ConfidenceMark, Empty, Icon, Panel, SectionHead, SourceButton, useAnalysis, Value } from '../components/ui.jsx'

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
  return (
    <div className="section">
      <SectionHead icon="calendar" title="Key dates & fees"
        subtitle="Screening requirements: the deadlines, EMD, fees and bid validity a bid must meet, with the latest amended values." />

      <div className="two-col wide-left">
        <Panel title="Important dates">
          {dates.length === 0 && otherDated.length === 0 ? <Empty>No dates were extracted.</Empty> : (
            <div className="table-wrap"><table className="grid">
              <thead><tr><th>Event</th><th>Date (current)</th><th>Source</th><th>Check</th></tr></thead>
              <tbody>
                {dates.map((d) => (
                  <tr key={d.key} id={`item-${d.key}`} className={focus === d.key || focus === d.originalKey ? 'focused' : ''}>
                    <td><strong>{d.label}</strong></td>
                    <td>
                      {d.value ? <span className="num strong">{d.value}</span> : <span className="muted">Not stated{d.original ? '' : ''}</span>}
                      {d.amended && <div className="was-line"><span className="struck">{d.original}</span> <span className="small muted">original</span></div>}
                      {!d.value && d.original && <div className="small muted">Original: {d.original}</div>}
                      {d.detail && typeof d.detail === 'object' && Object.keys(d.detail).filter((k) => k !== 'date' && k !== 'deadline').some((k) => d.detail[k]) && (
                        <div className="small muted">{Object.entries(d.detail).filter(([k, v]) => k !== 'date' && k !== 'deadline' && v !== null && v !== '').map(([k, v]) => `${humanize(k)}: ${typeof v === 'boolean' ? (v ? 'yes' : 'no') : v}`).join(' · ')}</div>
                      )}
                      {d.subject && <AmendedChip subject={d.subject} />}
                    </td>
                    <td><SourceButton refs={d.sources} compact /></td>
                    <td>{d.confidence ? <ConfidenceMark confidence={d.confidence} compact /> : <span className="muted">—</span>}</td>
                  </tr>
                ))}
                {otherDated.map((s) => (
                  <tr key={s.id}>
                    <td><strong>{s.title}</strong><div className="small muted">{s.clause}</div></td>
                    <td><span className="num strong">{s.current}</span>{s.original && <div className="was-line"><span className="struck">{s.original}</span> <span className="small muted">original</span></div>}
                      <AmendedChip subject={s.id} /></td>
                    <td>—</td><td>—</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </Panel>
        <Panel title="Timeline">
          {timeline.length === 0 ? <Empty>No dated events to place on a timeline.</Empty> : (
            <ol className="timeline">
              {timeline.map((t) => (
                <li key={t.key} className={t.amended ? 'amended' : ''}>
                  <span className="tl-dot" />
                  <span className="tl-date num">{t.value}</span>
                  <span className="tl-label">{t.label}{t.amended && <Icon name="history" size={12} title="Amended" />}</span>
                </li>
              ))}
            </ol>
          )}
        </Panel>
      </div>

      <Panel title="Fees, securities and validity">
        {fees.length === 0 ? <Empty>No fees or securities were extracted.</Empty> : (
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>Item</th><th>As printed</th><th>Source</th><th>Check</th></tr></thead>
            <tbody>{fees.map((f) => (
              <tr key={f.key} id={`item-${f.key}`} className={focus === f.key ? 'focused' : ''}>
                <td><strong>{f.label}</strong></td>
                <td><Amount f={f} />{f.subject && <> <AmendedChip subject={f.subject} /></>}</td>
                <td><SourceButton refs={f.sources} compact /></td>
                <td>{f.confidence ? <ConfidenceMark confidence={f.confidence} compact /> : <span className="muted">—</span>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Panel>

      {(securities.length > 0 || submission.length > 0) && (
        <div className="two-col">
          {securities.length > 0 && (
            <Panel title="Bid security and relaxations">
              <dl className="kv">{securities.map((f) => <div key={f.key} id={`item-${f.key}`}><dt>{f.label}</dt><dd><Value v={f.value} /></dd></div>)}</dl>
            </Panel>
          )}
          {submission.length > 0 && (
            <Panel title="Submission and participation">
              <dl className="kv">{submission.map((f) => <div key={f.key} id={`item-${f.key}`}><dt>{f.label}</dt><dd><Value v={f.value} />
                {f.confidence?.status === 'review' && <> <ConfidenceMark confidence={f.confidence} compact /></>}</dd></div>)}</dl>
            </Panel>
          )}
        </div>
      )}
    </div>
  )
}
