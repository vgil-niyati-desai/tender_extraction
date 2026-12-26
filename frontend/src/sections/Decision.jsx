import { useState } from 'react'
import { criterionStatusMeta, formatTimestamp } from '../lib/desk.js'
import { MARKS_NOT_FOUND, estimatedScore, groupName, marksNotFound, stillOpen } from '../lib/bid.js'
import { attentionLine, thresholdLines } from '../lib/glance.js'
import { walk } from '../lib/tqTree.js'
import BidStage from '../components/BidStage.jsx'
import { fmtNum, num } from '../lib/format.js'
import { Card, Chip, Empty, Icon, Lead, useAnalysis } from '../components/ui.jsx'

function auditWhat(a) {
  if (a.action === 'criterion') return `Eligibility ${a.target}: ${criterionStatusMeta(a.from).short} → ${criterionStatusMeta(a.to).short}`
  if (a.action === 'score') return `Self-score ${a.target}: ${a.from ?? '—'} → ${a.to ?? 'cleared'}`
  if (a.action === 'decision') return `Decision: ${a.to === 'bid' ? 'Bid' : 'No-bid'}`
  if (a.action === 'stage') return `Stage: ${a.from} → ${a.to}`
  return `${a.action}: ${a.from ?? ''} → ${a.to ?? ''}`
}

const VERDICT = {
  qualifies: { tone: 'ok', label: 'Qualifies' },
  on_track: { tone: 'ok', label: 'Above the minimum so far' },
  short_so_far: { tone: 'warn', label: 'Short of the minimum so far' },
  below: { tone: 'bad', label: 'Below the minimum' },
  none: { tone: 'muted', label: 'Not scored yet' },
}

function OpenItem({ tone, text, full, href }) {
  return (
    <li className={`dc-blocker tone-${tone}`}>
      <span className="dc-dot" aria-hidden="true" />
      <a className="dc-blocker-title" href={href} title={full && full !== text ? full : undefined}>{text}</a>
      <a className="dc-blocker-link" href={href} tabIndex={-1} aria-hidden="true"><Icon name="chevron" size={14} /></a>
    </li>
  )
}

/** Bid-stage eligibility at a glance: met / not met / need a document / not marked, the key thresholds, and blockers. */
function EligibilitySummary() {
  const { view, desk, display, readiness, sectionHref } = useAnalysis()
  const el = readiness.eligibility
  const thresholds = thresholdLines(view, display)
  const shown = new Set(thresholds.map((t) => t.id))
  const otherBlockers = readiness.blockers.filter((b) => !shown.has(b.row.id))
  const stats = [
    { key: 'meets', label: 'Met', n: el.meets, tone: 'ok' },
    { key: 'not_met', label: 'Not met', n: el.notMet, tone: 'bad' },
    { key: 'need_doc', label: 'Need a document', n: el.needDoc, tone: 'warn' },
    { key: 'unchecked', label: 'Not marked', n: el.unchecked, tone: 'muted' },
  ]
  return (
    <div className="dc-q dc-q-elig">
      <div className="dc-q-head">
        <h4>Bid-stage eligibility</h4>
        <a className="action-link" href={sectionHref('eligibility')}>Mark in Eligibility<Icon name="chevron" size={13} /></a>
      </div>
      {el.total === 0 ? (
        <p className="dc-muted">No bid-stage eligibility criteria were extracted.</p>
      ) : (
        <>
          <dl className="dc-stats" aria-label={`${el.checked} of ${el.total} marked`}>
            {stats.map((s) => (
              <div key={s.key} className={`dc-stat tone-${s.tone} ${s.n ? '' : 'is-zero'}`}>
                <dt>{s.label}</dt>
                <dd className="num">{s.n}</dd>
              </div>
            ))}
          </dl>
          <p className="dc-q-note">{el.checked} of {el.total} bid-stage criteria marked.</p>
        </>
      )}
      {thresholds.length > 0 && (
        <ul className="dc-thresholds">
          {thresholds.map((t) => {
            const entry = desk?.criteria?.[t.id]
            const st = criterionStatusMeta(entry?.status || 'not_checked')
            return (
              <li key={t.id}>
                <a className="dc-th-main" href={sectionHref('eligibility', t.id)} title={t.full}>
                  <span className="dc-th-label">{t.label}</span>
                  <span className="dc-th-value">{t.value}{t.amended && <span className="gl-amended">Amended</span>}</span>
                </a>
                <span className={`dc-th-status tone-text-${st.tone}`}>{st.short}</span>
                {entry?.note && <span className="dc-th-note">{entry.note}{entry.by ? ` · ${entry.by}` : ''}</span>}
              </li>
            )
          })}
        </ul>
      )}
      {otherBlockers.length > 0 && (
        <ul className="dc-thresholds">
          {otherBlockers.map((b) => {
            const st = criterionStatusMeta(b.status)
            return (
              <li key={b.row.id}>
                <a className="dc-th-main" href={sectionHref(b.row.stage === 'bid' ? 'eligibility' : 'conditions', b.row.id)}>
                  <span className="dc-th-label">{b.row.serial || b.row.id}{b.row.stage !== 'bid' ? ' · later stage' : ''}</span>
                  <span className="dc-th-value">{b.row.title}</span>
                </a>
                <span className={`dc-th-status tone-text-${st.tone}`}>{st.short}</span>
                {(b.note || b.by) && (
                  <span className="dc-th-note">{[b.note, b.by ? `${b.by}${b.at ? `, ${formatTimestamp(b.at)}` : ''}` : ''].filter(Boolean).join(' · ')}</span>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

/** Self-score per top-level technical criterion: { name, score, max, scored, leaves }. */
function criteriaScores(view, desk) {
  const scores = desk?.scores || {}
  return (view.technical?.tree || []).map((top) => {
    let score = 0
    let scored = 0
    let leaves = 0
    walk([top], (n) => {
      if (n.children.length || n.qualitative) return
      leaves += 1
      const m = n.id ? num(scores[n.id]?.marks) : null
      if (m !== null) { score += m; scored += 1 }
    })
    const name = top.kind === 'group' ? groupName(top) : `${top.serial ? `${top.serial} ` : ''}${top.title}`
    return { key: top.key, name, focus: top.id, score: Math.round(score * 100) / 100, max: top.effective || 0, scored, leaves }
  }).filter((c) => c.leaves > 0)
}

/** Estimated technical score from VGIL's self-scores against the tender's minimum. */
function ScoreSummary() {
  const { view, desk, sectionHref } = useAnalysis()
  const est = estimatedScore(view, desk)
  const verdict = VERDICT[est.verdict] || VERDICT.none
  const max = est.max || null
  const pct = (v) => `${Math.max(0, Math.min(100, (v / max) * 100))}%`
  return (
    <div className="dc-q dc-q-score">
      <div className="dc-q-head">
        <h4>Technical score</h4>
        {est.hasTechnical && <a className="action-link" href={sectionHref('technical')}>Self-score in Technical<Icon name="chevron" size={13} /></a>}
      </div>
      {!est.hasTechnical ? (
        <p className="dc-muted">{marksNotFound(view) ? MARKS_NOT_FOUND : 'This tender has no technical marks to self-score.'}</p>
      ) : (
        <>
          <p className="dc-score-line">
            Estimated technical score: <strong className="num">{fmtNum(est.score)}{max ? ` / ${fmtNum(max)}` : ''}</strong>
            {est.min != null && <> vs minimum <strong className="num">{fmtNum(est.min)}</strong></>}
            {est.unscored > 0 && <span className="dc-muted-inline"> · {est.unscored} {est.unscored === 1 ? 'item' : 'items'} not scored</span>}
          </p>
          {max && (
            <div className="dc-scorebar" aria-hidden="true">
              <span className={`dc-scorefill tone-${verdict.tone}`} style={{ width: pct(est.score) }} />
              {est.min != null && <span className="dc-scoremin" style={{ left: pct(est.min) }} />}
            </div>
          )}
          <div className="dc-verdict-line">
            <Chip tone={verdict.tone}>{verdict.label}</Chip>
            {est.min == null && <span className="dc-muted-inline">The tender states no minimum technical score.</span>}
          </div>
          <ul className="dc-crit">
            {criteriaScores(view, desk).map((c) => (
              <li key={c.key}>
                <a href={sectionHref('technical', c.focus || undefined)} className="dc-crit-name">{c.name}</a>
                <span className="dc-crit-val num">
                  {c.scored ? fmtNum(c.score) : '—'}<span className="dc-crit-max"> / {fmtNum(c.max)}</span>
                </span>
                {c.leaves > 1 && <span className="dc-crit-sub">{c.scored} of {c.leaves} scored</span>}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

export default function Decision() {
  const { view, desk, evaluator, deskActions, sectionHref } = useAnalysis()
  const currentDecision = desk?.decision
  const [editing, setEditing] = useState(false)
  const [choice, setChoice] = useState(() => currentDecision?.value || null)
  const [reason, setReason] = useState(() => currentDecision?.reason || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  if (!deskActions) return <Empty>Bid-desk workflow is not available in static view.</Empty>

  const audit = [...(desk?.audit || [])].reverse()
  const showForm = !currentDecision || editing
  const open = stillOpen(view, desk)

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

  return (
    <div className="section">
      <Lead>
        Decide whether VGIL bids for this tender: check the thresholds and the estimated score, clear what is still open, record Bid or No-bid with a reason, then move the bid through its stages.
      </Lead>

      <Card title="Can VGIL qualify?" sub="From the eligibility marks and technical self-scores on this desk" className="dc-qualify">
        <div className={`dc-qgrid ${view.technical.rows > 0 ? '' : 'no-tech'}`}>
          <EligibilitySummary />
          <ScoreSummary />
        </div>
      </Card>

      <Card title="Still open" count={open.length} sub="Before deciding">
        {open.length === 0 ? (
          <p className="dc-clear"><Icon name="checkCircle" size={16} />Nothing open. Eligibility is marked{view.technical.rows > 0 ? ' and every technical item has a self-score' : ''}.</p>
        ) : (
          <ul className="dc-blockers">
            {open.map((o) => <OpenItem key={o.key} tone={o.tone} text={attentionLine(o, view)} full={o.text} href={sectionHref(o.section, o.focus)} />)}
          </ul>
        )}
      </Card>

      <Card title="Bid / No-bid decision" sub={`Recorded as ${evaluator}`} className="dc-decision">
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

      <BidStage interactive />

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
