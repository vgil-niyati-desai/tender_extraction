import { useState } from 'react'
import { criterionStatusMeta, effectiveStage, formatTimestamp, PIPELINE_STAGES, stageBadge } from '../lib/desk.js'
import { fmtNum } from '../lib/format.js'
import { Card, Chip, Empty, Icon, Lead, useAnalysis } from '../components/ui.jsx'

function auditWhat(a) {
  if (a.action === 'criterion') return `Eligibility ${a.target}: ${criterionStatusMeta(a.from).short} → ${criterionStatusMeta(a.to).short}`
  if (a.action === 'score') return `Self-score ${a.target}: ${a.from ?? '—'} → ${a.to ?? 'cleared'}`
  if (a.action === 'decision') return `Decision: ${a.to === 'bid' ? 'Bid' : 'No-bid'}`
  if (a.action === 'stage') return `Stage: ${a.from} → ${a.to}`
  return `${a.action}: ${a.from ?? ''} → ${a.to ?? ''}`
}

function Blocker({ tone, title, detail, href, action }) {
  return (
    <li className={`dc-blocker tone-${tone}`}>
      <span className="dc-dot" aria-hidden="true" />
      <div className="dc-blocker-text">
        <span className="dc-blocker-title">{title}</span>
        {detail && <span className="dc-blocker-detail">{detail}</span>}
      </div>
      <a className="dc-blocker-link" href={href}>{action}<Icon name="chevron" size={14} /></a>
    </li>
  )
}

export default function Decision() {
  const { view, desk, readiness, evaluator, deskActions, sectionHref } = useAnalysis()
  const currentDecision = desk?.decision
  const [editing, setEditing] = useState(false)
  const [choice, setChoice] = useState(() => currentDecision?.value || null)
  const [reason, setReason] = useState(() => currentDecision?.reason || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const [reopenMode, setReopenMode] = useState(false)
  const [reopenNote, setReopenNote] = useState('')
  const [resultChoice, setResultChoice] = useState('won')
  const [resultNote, setResultNote] = useState('')
  const [stageError, setStageError] = useState('')

  if (!deskActions) return <Empty>Bid-desk workflow is not available in static view.</Empty>

  const badge = stageBadge(desk)
  const eff = effectiveStage(desk)
  const el = readiness.eligibility
  const tech = readiness.technical
  const currentStage = desk?.stage || 'screening'
  const audit = [...(desk?.audit || [])].reverse()
  const hasTech = view.technical.rows > 0
  const showForm = !currentDecision || editing

  // Everything still open before a decision
  const blockers = []
  if (el.unchecked > 0) {
    blockers.push({
      key: 'unchecked', tone: 'muted', href: sectionHref('eligibility'), action: 'Mark',
      title: `${el.unchecked} of ${el.total} bid-stage eligibility ${el.total === 1 ? 'criterion' : 'criteria'} not marked yet`,
    })
  }
  for (const b of readiness.blockers) {
    const isBad = b.status === 'not_met'
    blockers.push({
      key: b.row.id, tone: isBad ? 'bad' : 'warn', action: 'Open',
      href: sectionHref(b.row.stage === 'bid' ? 'eligibility' : 'conditions', b.row.id),
      title: `${isBad ? "Doesn't meet" : 'Need a document'}: ${b.row.serial ? `${b.row.serial} ` : ''}${b.row.title}`,
      detail: [b.note, b.by ? `${b.by}${b.at ? `, ${formatTimestamp(b.at)}` : ''}` : ''].filter(Boolean).join(' · '),
    })
  }
  if (hasTech && tech.scoredCount < tech.leafCount) {
    blockers.push({
      key: 'score', tone: 'muted', href: sectionHref('technical'), action: 'Score',
      title: `${tech.leafCount - tech.scoredCount} of ${tech.leafCount} technical items have no self-score`,
    })
  }
  if (hasTech && tech.meetsMin === false) {
    blockers.push({
      key: 'min', tone: 'bad', href: sectionHref('technical'), action: 'Review',
      title: `Self-score ${fmtNum(tech.selfScore)} is below the qualifying minimum of ${fmtNum(tech.minTech)}`,
    })
  }

  const submitDecision = async (e) => {
    e.preventDefault()
    if (!choice) { setError('Choose Bid or No-bid.'); return }
    if (!reason.trim()) { setError(choice === 'no_bid' ? 'Enter the reason for not bidding.' : 'Enter the reason for bidding.'); return }
    setBusy(true)
    setError('')
    try {
      await deskActions.submitDecision(choice, reason.trim())
      setEditing(false)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const startEdit = () => {
    setChoice(currentDecision?.value || null)
    setReason(currentDecision?.reason || '')
    setError('')
    setEditing(true)
  }

  const advanceStage = async (stage, opts = {}) => {
    setBusy(true)
    setStageError('')
    try {
      await deskActions.updateStage(stage, opts)
      setReopenMode(false)
      setReopenNote('')
    } catch (err) {
      setStageError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const stages = [...PIPELINE_STAGES.filter((s) => s.key !== 'new'), ...(eff === 'discarded' ? [{ key: 'discarded', label: 'Discarded (No-bid)' }] : [])]
  const stageIdx = stages.findIndex((s) => s.key === eff)

  return (
    <div className="section">
      <Lead>
        Decide whether VGIL bids for this tender. Clear what is still open below, record Bid or No-bid with a reason, then move the bid through its stages.
      </Lead>

      <div className="dc-grid">
        <Card title="Bid / No-bid decision" sub={`Recorded as ${evaluator}`}>
          {!showForm ? (
            <div className="dc-decided">
              <div className={`dc-verdict ${currentDecision.value === 'bid' ? 'is-bid' : 'is-nobid'}`}>
                <Icon name={currentDecision.value === 'bid' ? 'checkCircle' : 'xCircle'} size={22} />
                <span>{currentDecision.value === 'bid' ? 'Bid' : 'No-bid'}</span>
              </div>
              <div>
                <span className="dc-label">Reason</span>
                <p className="dc-reason">{currentDecision.reason}</p>
              </div>
              <p className="dc-by">
                {currentDecision.by}{currentDecision.at ? ` · ${formatTimestamp(currentDecision.at)}` : ''}
              </p>
              <div><button type="button" className="btn small" onClick={startEdit}>Change decision</button></div>
            </div>
          ) : (
            <form className="dc-form" onSubmit={submitDecision}>
              <div className="dc-choice" role="radiogroup" aria-label="Decision">
                <button
                  type="button"
                  role="radio"
                  aria-checked={choice === 'bid'}
                  className={`dc-option is-bid ${choice === 'bid' ? 'selected' : ''}`}
                  onClick={() => { setChoice('bid'); setError('') }}
                >
                  <Icon name="checkCircle" size={20} />
                  <span><strong>Bid</strong><small>Prepare and submit a bid</small></span>
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={choice === 'no_bid'}
                  className={`dc-option is-nobid ${choice === 'no_bid' ? 'selected' : ''}`}
                  onClick={() => { setChoice('no_bid'); setError('') }}
                >
                  <Icon name="xCircle" size={20} />
                  <span><strong>No-bid</strong><small>Move the tender to Discarded</small></span>
                </button>
              </div>

              <div className="dc-field">
                <label htmlFor="decision-reason" className="dc-label">Reason</label>
                <textarea
                  id="decision-reason"
                  rows={4}
                  value={reason}
                  onChange={(e) => { setReason(e.target.value); if (error) setError('') }}
                  placeholder={choice === 'no_bid'
                    ? 'Why VGIL will not bid, e.g. turnover below the requirement, no matching project experience'
                    : 'Why VGIL should bid, and how any open points above will be closed'}
                />
              </div>

              {error && <p className="dc-error" role="alert">{error}</p>}

              <div className="dc-foot">
                {editing && <button type="button" className="btn ghost" onClick={() => setEditing(false)}>Cancel</button>}
                <button type="submit" className="btn primary" disabled={busy || !choice}>
                  {busy ? 'Saving…' : choice === 'no_bid' ? 'Save No-bid' : choice === 'bid' ? 'Save Bid' : 'Save decision'}
                </button>
              </div>
            </form>
          )}
        </Card>

        <Card title="Still open" count={blockers.length} sub="Before deciding">
          {blockers.length === 0 ? (
            <p className="dc-clear"><Icon name="checkCircle" size={16} />Nothing open. Eligibility is marked{hasTech ? ' and every technical item has a self-score' : ''}.</p>
          ) : (
            <ul className="dc-blockers">
              {blockers.map(({ key, ...b }) => <Blocker key={key} {...b} />)}
            </ul>
          )}
        </Card>
      </div>

      <Card title="Bid stage" sub={`Now: ${badge.label}`}>
        <ol className="dc-stages">
          {stages.map((st, i) => (
            <li key={st.key} className={`dc-stage ${i < stageIdx ? 'done' : ''} ${i === stageIdx ? 'current' : ''} ${st.key === 'discarded' ? 'is-discarded' : ''}`}>
              <span className="dc-stage-dot" aria-hidden="true">{i < stageIdx ? <Icon name="check" size={12} /> : null}</span>
              <span>{st.key === 'result' && desk?.result ? `Result: ${desk.result.value}` : st.label}</span>
            </li>
          ))}
        </ol>

        {eff === 'discarded' && currentDecision?.reason && (
          <p className="dc-note"><span className="dc-label">Discard reason</span>{currentDecision.reason}</p>
        )}

        {currentDecision?.value === 'bid' && (
          <div className="dc-stage-actions">
            <div className="dc-row">
              <span className="dc-label">Move to</span>
              {[
                { key: 'decided', label: 'Bid decided' },
                { key: 'preparing', label: 'Preparing' },
                { key: 'submitted', label: 'Submitted' },
              ].map((st) => (
                <button
                  key={st.key}
                  type="button"
                  disabled={busy || currentStage === st.key}
                  className={`btn small ${currentStage === st.key ? 'dc-current' : ''}`}
                  onClick={() => advanceStage(st.key)}
                >
                  {st.label}
                </button>
              ))}
            </div>
            <div className="dc-row">
              <span className="dc-label">Result</span>
              {desk?.result && (
                <Chip tone={desk.result.value === 'won' ? 'ok' : desk.result.value === 'lost' ? 'bad' : 'muted'}>
                  {desk.result.value}{desk.result.note ? `: ${desk.result.note}` : ''}
                </Chip>
              )}
              <select className="select-box" value={resultChoice} onChange={(e) => setResultChoice(e.target.value)} aria-label="Tender result">
                <option value="won">Won</option>
                <option value="lost">Lost</option>
                <option value="cancelled">Cancelled</option>
              </select>
              <input
                type="text"
                className="dc-input"
                value={resultNote}
                onChange={(e) => setResultNote(e.target.value)}
                placeholder="Note, e.g. L1 by 3%"
                aria-label="Result note"
              />
              <button
                type="button"
                className="btn small"
                disabled={busy}
                onClick={() => advanceStage('result', { result: resultChoice, note: resultNote.trim() })}
              >
                Save result
              </button>
            </div>
          </div>
        )}

        {!currentDecision && <p className="dc-muted">Record a Bid decision to move this tender to Preparing, Submitted and Result.</p>}

        {currentStage !== 'screening' && (
          <div className="dc-reopen">
            {!reopenMode ? (
              <button type="button" className="btn small ghost" onClick={() => setReopenMode(true)}>Reopen to screening</button>
            ) : (
              <div className="dc-row">
                <label className="dc-label" htmlFor="reopen-note">Why reopen</label>
                <input
                  id="reopen-note"
                  type="text"
                  className="dc-input"
                  value={reopenNote}
                  onChange={(e) => setReopenNote(e.target.value)}
                  placeholder="e.g. Corrigendum relaxed the turnover threshold"
                />
                <button
                  type="button"
                  className="btn small"
                  disabled={busy || !reopenNote.trim()}
                  onClick={() => advanceStage('screening', { note: reopenNote.trim() })}
                >
                  Reopen
                </button>
                <button type="button" className="btn small ghost" onClick={() => setReopenMode(false)}>Cancel</button>
              </div>
            )}
          </div>
        )}

        {stageError && <p className="dc-error" role="alert">{stageError}</p>}
      </Card>

      <Card title="Activity log" count={audit.length} sub="Eligibility marks, self-scores, decisions and stage changes, newest first">
        {audit.length === 0 ? (
          <p className="dc-muted">Nothing recorded for this tender yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="grid dc-audit">
              <thead><tr><th>When</th><th>Who</th><th>What</th><th>Note</th></tr></thead>
              <tbody>
                {audit.map((a, i) => (
                  <tr key={i}>
                    <td className="num dc-when">{formatTimestamp(a.at)}</td>
                    <td>{a.by || '—'}</td>
                    <td>{auditWhat(a)}</td>
                    <td className="dc-audit-note">{a.note || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  )
}
