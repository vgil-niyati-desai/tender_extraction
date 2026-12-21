import { useState } from 'react'
import { DISCARDED_STAGE, effectiveStage, formatTimestamp, PIPELINE_STAGES, stageBadge } from '../lib/desk.js'
import { estimatedScore } from '../lib/bid.js'
import { fmtNum } from '../lib/format.js'
import { Card, Chip, Icon, useAnalysis } from './ui.jsx'

const RESULT_LABEL = { won: 'Won', lost: 'Lost', cancelled: 'Cancelled' }
const RESULT_TONE = { won: 'ok', lost: 'bad', cancelled: 'muted' }

function byLine(entry) {
  if (!entry) return ''
  return [entry.by, entry.at ? formatTimestamp(entry.at) : ''].filter(Boolean).join(' · ')
}

/** Per-stage status lines and links, from the desk and the view. */
function stageSteps({ view, desk, readiness, sectionHref, onDecisionPage }) {
  const eff = effectiveStage(desk)
  const discarded = eff === 'discarded'
  const stages = discarded
    ? [...PIPELINE_STAGES.filter((s) => s.key === 'new' || s.key === 'screening'), { ...DISCARDED_STAGE, label: 'No-bid (discarded)' }]
    : PIPELINE_STAGES
  const idx = Math.max(0, stages.findIndex((s) => s.key === eff))
  const el = readiness.eligibility
  const est = estimatedScore(view, desk)
  const decision = desk?.decision || null
  const result = desk?.result || null

  return stages.map((st, i) => {
    const state = i < idx ? 'done' : i === idx ? 'current' : 'todo'
    const reached = i <= idx
    const lines = []
    const links = []
    let tone = null
    if (st.key === 'new') {
      lines.push(reached && i < idx ? 'On the bid desk.' : 'On the bid desk. Nothing marked or scored yet.')
    } else if (st.key === 'screening') {
      if (el.total > 0) {
        const parts = [`${el.checked} of ${el.total} bid-stage eligibility criteria marked`]
        if (el.meets) parts.push(`${el.meets} met`)
        if (el.notMet) parts.push(`${el.notMet} not met`)
        if (el.needDoc) parts.push(`${el.needDoc} ${el.needDoc === 1 ? 'needs' : 'need'} a document`)
        lines.push({ text: parts.join(' · '), tone: el.notMet ? 'bad' : el.needDoc ? 'warn' : null })
        links.push({ label: 'Eligibility', href: sectionHref('eligibility') })
      } else {
        lines.push('No bid-stage eligibility criteria were extracted.')
      }
      if (est.hasTechnical) {
        let t = est.scored
          ? `Estimated technical score ${fmtNum(est.score)}${est.max != null ? ` / ${fmtNum(est.max)}` : ''}`
          : 'Technical items not self-scored yet'
        if (est.min != null) t += ` · minimum ${fmtNum(est.min)}`
        if (est.scored && est.unscored) t += ` · ${est.unscored} of ${est.items} not scored`
        lines.push({ text: t, tone: est.verdict === 'below' ? 'bad' : est.verdict === 'short_so_far' ? 'warn' : null })
        links.push({ label: 'Technical', href: sectionHref('technical') })
      }
    } else if (st.key === 'decided') {
      if (decision?.value === 'bid') {
        lines.push({ text: 'Decided to bid.', tone: 'ok' })
        if (decision.reason) lines.push({ text: decision.reason, quote: true })
        if (byLine(decision)) lines.push({ text: byLine(decision), meta: true })
      } else {
        lines.push('Not decided yet.')
        if (!onDecisionPage) links.push({ label: 'Decide', href: sectionHref('decision') })
      }
    } else if (st.key === 'discarded') {
      tone = 'bad'
      lines.push({ text: 'Decided not to bid. The tender is in Discarded.', tone: 'bad' })
      if (decision?.reason) lines.push({ text: decision.reason, quote: true })
      if (byLine(decision)) lines.push({ text: byLine(decision), meta: true })
    } else if (st.key === 'preparing') {
      lines.push(reached ? 'Bid documents being prepared.' : 'After a Bid decision.')
    } else if (st.key === 'submitted') {
      lines.push(reached ? 'Bid submitted to the authority.' : 'Once the bid is uploaded.')
    } else if (st.key === 'result') {
      if (result?.value) {
        tone = RESULT_TONE[result.value] || null
        lines.push({ text: `${RESULT_LABEL[result.value] || result.value}${result.note ? `: ${result.note}` : ''}`, tone })
        if (byLine(result)) lines.push({ text: byLine(result), meta: true })
      } else {
        lines.push(reached ? 'Result not recorded yet.' : 'Won, lost or cancelled.')
      }
    }
    return { key: st.key, label: st.label, state, tone, lines, links, n: i + 1 }
  })
}

/** Stage controls for the Bid decision page: move the bid on, record the result, or reopen it to screening. */
function StageActions() {
  const { desk, deskActions } = useAnalysis()
  const [busy, setBusy] = useState(false)
  const [reopenMode, setReopenMode] = useState(false)
  const [reopenNote, setReopenNote] = useState('')
  const [resultChoice, setResultChoice] = useState('won')
  const [resultNote, setResultNote] = useState('')
  const [stageError, setStageError] = useState('')
  if (!deskActions) return null
  const currentDecision = desk?.decision
  const currentStage = desk?.stage || 'screening'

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
    <div className="bstage-actions">
      {currentDecision?.value === 'bid' && (
        <>
          <div className="bstage-field">
            <span className="field-label">Move the bid to</span>
            <div className="bstage-row">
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
          </div>
          <div className="bstage-field">
            <span className="field-label">Result</span>
            {desk?.result && (
              <div>
                <Chip tone={RESULT_TONE[desk.result.value] || 'muted'}>
                  {desk.result.value}{desk.result.note ? `: ${desk.result.note}` : ''}
                </Chip>
              </div>
            )}
            <div className="bstage-row">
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
        </>
      )}

      {!currentDecision && (
        <p className="bstage-hint">Record a Bid decision above to move this tender to Preparing, Submitted and Result.</p>
      )}
      {currentDecision?.value === 'no_bid' && currentStage === 'screening' && (
        <p className="bstage-hint">Change the decision above to Bid to take this tender forward.</p>
      )}

      {currentStage !== 'screening' && (
        <div className="bstage-field bstage-reopen">
          {!reopenMode ? (
            <div><button type="button" className="btn small ghost" onClick={() => setReopenMode(true)}>Reopen to screening</button></div>
          ) : (
            <>
              <label className="field-label" htmlFor="reopen-note">Why reopen</label>
              <div className="bstage-row">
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
            </>
          )}
        </div>
      )}

      {stageError && <p className="dc-error" role="alert">{stageError}</p>}
    </div>
  )
}

/**
 * "Where this bid stands": the bid-desk pipeline (New → Screening → Bid decided → Preparing → Submitted → Result,
 * or → No-bid), with each stage's status. `interactive` adds the stage controls (Bid decision page).
 */
export default function BidStage({ interactive = false, className = '' }) {
  const { view, desk, readiness, sectionHref } = useAnalysis()
  if (!readiness) return null
  const badge = stageBadge(desk)
  const steps = stageSteps({ view, desk, readiness, sectionHref, onDecisionPage: interactive })

  const list = (
    <ol className="bstage-list">
      {steps.map((s) => (
        <li key={s.key} className={`bstage is-${s.state} ${s.tone ? `tone-${s.tone}` : ''}`}>
          <span className="bstage-mark" aria-hidden="true">
            {s.state === 'done' ? <Icon name="check" size={13} /> : s.key === 'discarded' ? <Icon name="x" size={13} /> : s.n}
          </span>
          <div className="bstage-body">
            <div className="bstage-title">
              {s.label}
              {s.state === 'current' && <span className="bstage-now">Now</span>}
            </div>
            {s.lines.map((l, i) => {
              const line = typeof l === 'string' ? { text: l } : l
              return (
                <p key={i} className={`bstage-text ${line.quote ? 'is-quote' : ''} ${line.meta ? 'is-meta' : ''} ${line.tone ? `tone-text-${line.tone}` : ''}`}>
                  {line.text}
                </p>
              )
            })}
            {s.links.length > 0 && (
              <div className="bstage-links">
                {s.links.map((l) => <a key={l.label} className="action-link" href={l.href}>{l.label}<Icon name="chevron" size={13} /></a>)}
              </div>
            )}
          </div>
        </li>
      ))}
    </ol>
  )

  return (
    <Card
      title="Where this bid stands"
      sub={interactive ? 'Move the bid through its stages once it is decided' : "VGIL's bid desk for this tender, stage by stage"}
      actions={<Chip tone={badge.tone}>{badge.label}</Chip>}
      className={`bstage-card ${interactive ? 'is-interactive' : ''} ${className}`}
    >
      {interactive ? (
        <div className="bstage-split">
          {list}
          <StageActions />
        </div>
      ) : list}
    </Card>
  )
}
