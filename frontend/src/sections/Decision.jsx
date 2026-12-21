import { useState } from 'react'
import { criterionStatusMeta, formatTimestamp, stageBadge } from '../lib/desk.js'
import { fmtNum } from '../lib/format.js'
import { Card, Chip, Empty, Icon, Lead, useAnalysis } from '../components/ui.jsx'

function auditLabel(a) {
  if (a.action === 'criterion') return `Eligibility (${a.target}): ${criterionStatusMeta(a.from).short} → ${criterionStatusMeta(a.to).short}`
  if (a.action === 'score') return `Technical self-score (${a.target}): ${a.from ?? '—'} → ${a.to ?? 'cleared'}`
  if (a.action === 'decision') return `Decision: ${a.to === 'bid' ? 'Bid' : 'No-bid'}`
  if (a.action === 'stage') return `Pipeline stage: ${a.from} → ${a.to}`
  return `${a.action}: ${a.from ?? ''} → ${a.to ?? ''}`
}

export default function Decision() {
  const { view, desk, readiness, evaluator, deskActions, sectionHref } = useAnalysis()
  const [choice, setChoice] = useState(() => desk?.decision?.value || 'bid')
  const [reason, setReason] = useState(() => desk?.decision?.reason || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const [reopenMode, setReopenMode] = useState(false)
  const [reopenNote, setReopenNote] = useState('')
  const [resultChoice, setResultChoice] = useState('won')
  const [resultNote, setResultNote] = useState('')
  const [stageError, setStageError] = useState('')

  if (!deskActions) return <Empty>Bid-desk workflow is not available in static view.</Empty>

  const badge = stageBadge(desk)
  const el = readiness.eligibility
  const tech = readiness.technical
  const blockers = readiness.blockers
  const currentDecision = desk?.decision
  const currentStage = desk?.stage || 'screening'
  const audit = [...(desk?.audit || [])].reverse()

  const submitDecision = async (e) => {
    e.preventDefault()
    if (!reason.trim()) {
      setError('Enter a reason for the Bid / No-bid decision.')
      return
    }
    setBusy(true)
    setError('')
    try {
      await deskActions.submitDecision(choice, reason.trim())
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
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

  return (
    <div className="section">
      <Lead>Record VGIL&apos;s Bid / No-bid decision with a required reason, review open eligibility blockers, move the tender across pipeline stages, and inspect the decision log.</Lead>

      {/* Readiness overview */}
      <div className="facts-grid">
        <div className="fact-tile">
          <span className="fact-label"><Icon name="gavel" size={13} />Current stage</span>
          <div className="fact-val"><Chip tone={badge.tone}>{badge.label}</Chip></div>
          <div className="fact-sub">
            {currentDecision ? `Decided by ${currentDecision.by}` : 'Awaiting Bid / No-bid decision'}
          </div>
        </div>

        <div className="fact-tile">
          <span className="fact-label"><Icon name="shield" size={13} />Eligibility screening</span>
          <div className="fact-val num">{el.checked} / {el.total} checked</div>
          <div className="fact-sub">
            <span className="tone-text-ok">{el.meets} meets</span>
            {el.notMet > 0 && <> · <span className="tone-text-bad">{el.notMet} doesn&apos;t meet</span></>}
            {el.needDoc > 0 && <> · <span className="tone-text-warn">{el.needDoc} need doc</span></>}
          </div>
        </div>

        <div className="fact-tile">
          <span className="fact-label"><Icon name="scale" size={13} />Technical self-score</span>
          <div className="fact-val num">
            {view.technical.rows === 0 ? 'No technical scoring'
              : tech.scoredCount > 0 ? `${fmtNum(tech.selfScore)}${tech.statedTotal ? ` / ${fmtNum(tech.statedTotal)}` : ''}` : 'Not scored'}
          </div>
          <div className="fact-sub">
            {tech.minTech !== null
              ? `Qualifying min: ${fmtNum(tech.minTech)}${tech.meetsMin === true ? ' (meets)' : tech.meetsMin === false ? ' (below min)' : ''}`
              : view.technical.rows > 0 ? 'No minimum stated' : 'L1 / eligibility-only tender'}
          </div>
        </div>

        <div className="fact-tile">
          <span className="fact-label"><Icon name="flag" size={13} />Extraction review items</span>
          <div className="fact-val num">{view.review.count}</div>
          <div className="fact-sub">
            {view.review.count > 0
              ? <a href={sectionHref('review')}>Inspect flagged items</a>
              : 'All items verified against source'}
          </div>
        </div>
      </div>

      {/* Automatic blockers list */}
      <Card
        title="Eligibility blockers & missing documents"
        count={blockers.length}
        sub="Automatically gathered from criteria marked “Doesn't meet” or “Need a document”"
        actions={<a className="btn small ghost" href={sectionHref('eligibility')}>Go to Eligibility</a>}
      >
        {blockers.length === 0 ? (
          <Empty icon="checkCircle">
            {el.checked === 0
              ? 'No blockers yet — start checking bid-stage criteria in Eligibility.'
              : 'No blockers recorded. None of the checked criteria are marked “Doesn\'t meet” or “Need a document”.'}
          </Empty>
        ) : (
          <ul className="blocker-list">
            {blockers.map((b) => {
              const isBad = b.status === 'not_met'
              return (
                <li key={b.row.id} className={`blocker-item ${isBad ? 'is-bad' : 'is-warn'}`}>
                  <div style={{ display: 'grid', gap: 3 }}>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                      <Chip tone={isBad ? 'bad' : 'warn'} icon={isBad ? 'xCircle' : 'clock'}>
                        {isBad ? "Doesn't meet" : 'Need a document'}
                      </Chip>
                      <strong>{b.row.serial ? `${b.row.serial} · ` : ''}{b.row.title}</strong>
                    </div>
                    {b.note && <p className="small">{b.note}</p>}
                    {b.by && <span className="small muted">Flagged by {b.by}{b.at ? ` · ${formatTimestamp(b.at)}` : ''}</span>}
                  </div>
                  <a
                    className="btn small"
                    href={sectionHref(b.row.stage === 'bid' ? 'eligibility' : 'conditions', b.row.id)}
                  >
                    Open
                  </a>
                </li>
              )
            })}
          </ul>
        )}
      </Card>

      <div className="two-col">
        {/* Bid / No-bid Decision Form */}
        <Card title="Bid / No-bid decision" sub={`Recorded under ${evaluator}`}>
          {currentDecision && (
            <div className={`banner ${currentDecision.value === 'bid' ? 'ok' : 'bad'}`}>
              <Icon name={currentDecision.value === 'bid' ? 'checkCircle' : 'xCircle'} size={16} />
              <div>
                <strong>Current decision: {currentDecision.value === 'bid' ? 'Bid (Pursue)' : 'No-bid (Discarded)'}</strong>
                <div className="small" style={{ marginTop: 2 }}>{currentDecision.reason}</div>
                <div className="small muted" style={{ marginTop: 2 }}>
                  By {currentDecision.by}{currentDecision.at ? ` · ${formatTimestamp(currentDecision.at)}` : ''}
                </div>
              </div>
            </div>
          )}

          <form style={{ display: 'grid', gap: 12 }} onSubmit={submitDecision}>
            <div className="decision-choices">
              <button
                type="button"
                className={`decision-option bid ${choice === 'bid' ? 'selected' : ''}`}
                onClick={() => setChoice('bid')}
              >
                <strong><Icon name="checkCircle" size={16} />Bid — pursue tender</strong>
                <span>Move into bid preparation and submission pipeline.</span>
              </button>
              <button
                type="button"
                className={`decision-option no-bid ${choice === 'no_bid' ? 'selected' : ''}`}
                onClick={() => setChoice('no_bid')}
              >
                <strong><Icon name="xCircle" size={16} />No-bid — discard tender</strong>
                <span>Moves to Discarded with your recorded reason.</span>
              </button>
            </div>

            {choice === 'bid' && blockers.length > 0 && (
              <p className="banner warn small">
                <Icon name="alert" size={14} />
                <span>Note: {blockers.length} eligibility {blockers.length === 1 ? 'blocker is' : 'blockers are'} still open above. Mention how they will be resolved in your reason.</span>
              </p>
            )}

            <div style={{ display: 'grid', gap: 5 }}>
              <label htmlFor="decision-reason" className="label" style={{ marginBottom: 0 }}>Reason (required)</label>
              <textarea
                id="decision-reason"
                rows={3}
                value={reason}
                onChange={(e) => { setReason(e.target.value); if (error) setError('') }}
                placeholder={choice === 'bid'
                  ? 'Why VGIL should pursue this tender (qualifications met, strategic fit, consortium plan)…'
                  : 'Why VGIL should not bid (e.g., turnover below ₹20 Cr, missing ISO certification, insufficient time)…'}
                style={{ width: '100%', padding: '8px 10px', border: '1px solid var(--line-strong)', borderRadius: 8 }}
              />
            </div>

            {error && <p className="banner bad small">{error}</p>}

            <div className="form-foot">
              <span className="small muted">Evaluator: <strong>{evaluator}</strong></span>
              <button type="submit" className={`btn ${choice === 'bid' ? 'ok' : 'danger'}`} disabled={busy}>
                {busy ? 'Saving…' : choice === 'bid' ? 'Record Bid decision' : 'Record No-bid (Discard)'}
              </button>
            </div>
          </form>
        </Card>

        {/* Pipeline Stage Progression */}
        <Card title="Pipeline progression" sub="Move approved bids through submission and outcome">
          {currentDecision?.value === 'bid' ? (
            <div style={{ display: 'grid', gap: 12 }}>
              <div className="stage-flow">
                {[
                  { key: 'decided', label: 'Decided (Bid)' },
                  { key: 'preparing', label: 'Preparing' },
                  { key: 'submitted', label: 'Submitted' },
                ].map((st) => (
                  <button
                    key={st.key}
                    type="button"
                    disabled={busy || currentStage === st.key}
                    className={`stage-btn ${currentStage === st.key ? 'current' : ''}`}
                    onClick={() => advanceStage(st.key)}
                  >
                    {currentStage === st.key && <Icon name="check" size={13} />}
                    {st.label}
                  </button>
                ))}
              </div>

              <div style={{ padding: 12, background: '#fafbfc', border: '1px solid var(--line)', borderRadius: 8, display: 'grid', gap: 8 }}>
                <span className="label" style={{ marginBottom: 0 }}>Record final tender outcome</span>
                {desk?.result && (
                  <p className="small strong">
                    Saved outcome: <Chip tone={desk.result.value === 'won' ? 'ok' : desk.result.value === 'lost' ? 'bad' : 'muted'}>{desk.result.value.toUpperCase()}</Chip>
                    {desk.result.note && ` — ${desk.result.note}`}
                  </p>
                )}
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  <select className="select-box" value={resultChoice} onChange={(e) => setResultChoice(e.target.value)} aria-label="Tender result">
                    <option value="won">Won</option>
                    <option value="lost">Lost</option>
                    <option value="cancelled">Cancelled</option>
                  </select>
                  <input
                    type="text"
                    value={resultNote}
                    onChange={(e) => setResultNote(e.target.value)}
                    placeholder="Outcome note (e.g., L1 by 3%, H1 QCBS score)…"
                    style={{ flex: '1 1 160px', height: 32, padding: '0 10px', border: '1px solid var(--line-strong)', borderRadius: 8 }}
                  />
                  <button
                    type="button"
                    className="btn small primary"
                    disabled={busy}
                    onClick={() => advanceStage('result', { result: resultChoice, note: resultNote.trim() })}
                  >
                    Save result
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <p className="small muted">
              {currentDecision?.value === 'no_bid'
                ? 'This tender is currently discarded (No-bid). Reopen it to screening below if circumstances or corrigenda change.'
                : 'Record a “Bid” decision first to move this tender into Preparing, Submitted, and Result.'}
            </p>
          )}

          {currentStage !== 'screening' && (
            <div style={{ borderTop: '1px solid var(--line)', paddingTop: 12, display: 'grid', gap: 8 }}>
              {!reopenMode ? (
                <div>
                  <button type="button" className="btn small" onClick={() => setReopenMode(true)}>
                    Reopen to screening…
                  </button>
                </div>
              ) : (
                <div style={{ display: 'grid', gap: 8 }}>
                  <label className="label" htmlFor="reopen-note" style={{ marginBottom: 0 }}>Why are you reopening this tender to screening?</label>
                  <input
                    id="reopen-note"
                    type="text"
                    value={reopenNote}
                    onChange={(e) => setReopenNote(e.target.value)}
                    placeholder="e.g., Corrigendum relaxed turnover threshold to ₹20 Cr"
                    style={{ height: 34, padding: '0 10px', border: '1px solid var(--line-strong)', borderRadius: 8 }}
                  />
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      className="btn small primary"
                      disabled={busy || !reopenNote.trim()}
                      onClick={() => advanceStage('screening', { note: reopenNote.trim() })}
                    >
                      Confirm reopen
                    </button>
                    <button type="button" className="btn small ghost" onClick={() => setReopenMode(false)}>Cancel</button>
                  </div>
                </div>
              )}
            </div>
          )}

          {stageError && <p className="banner bad small">{stageError}</p>}
        </Card>
      </div>

      {/* Audit log */}
      <Card title="Decision & activity audit log" count={audit.length} sub="Every saved eligibility check, self-score, decision, and stage change">
        {audit.length === 0 ? (
          <Empty icon="logbook">No desk activity recorded for this tender yet.</Empty>
        ) : (
          <ul className="audit-list">
            {audit.map((a, i) => (
              <li key={i}>
                <div className="small muted num">{formatTimestamp(a.at)}</div>
                <div>
                  <div><strong>{a.by}</strong> · {auditLabel(a)}</div>
                  {a.note && <div className="small muted" style={{ marginTop: 2 }}>“{a.note}”</div>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  )
}
