// Suggested technical marks from VGIL's own documents, shown beside (never instead of) the team's own scores.
import { formatTimestamp } from '../lib/desk.js'
import { elapsedText, groupProof } from '../lib/evidence.js'
import { fmtNum } from '../lib/format.js'
import { sumRows, techSuggestionOf, unitProof } from '../lib/techEvidence.js'
import { Icon } from '../components/ui.jsx'
import { List, PersonDecides, ProofGroup, ReadNote } from './EvidenceCheck.jsx'

const f = (x) => fmtNum(x ?? 0)

function Dot({ tone }) {
  return <span className={`ev-dot tone-${tone}`} aria-hidden="true" />
}

/** Proven / possible / for a person / not found, as one bar with the four figures under it. */
function MarksBar({ t, size = 'large' }) {
  const max = t.max || (t.proven || 0) + (t.possible || 0) + (t.person || 0) + (t.notAvailable || 0)
  const parts = [
    ['proven', 'Proven', t.proven],
    ['possible', 'Possible', t.possible],
    ['person', 'For a person to score', t.person],
    ['none', 'Not found', t.notAvailable],
  ]
  return (
    <div className={`te-marks te-marks-${size}`}>
      {max > 0 && (
        <div className="te-bar" role="img" aria-label={parts.map(([, l, v]) => `${l} ${f(v)}`).join(', ') + ` of ${f(max)} marks`}>
          {parts.map(([k, , v]) => (v > 0 ? <span key={k} className={`te-seg te-${k}`} style={{ width: `${(v / max) * 100}%` }} /> : null))}
        </div>
      )}
      <dl className="te-figures">
        {parts.map(([k, label, v]) => (
          <div key={k} className={`te-fig te-fig-${k}`}>
            <dt><span className={`te-key te-${k}`} aria-hidden="true" />{label}</dt>
            <dd className="num">{f(v)}</dd>
          </div>
        ))}
        {max > 0 && <div className="te-fig te-fig-max"><dt>Of</dt><dd className="num">{f(max)}</dd></div>}
      </dl>
    </div>
  )
}

/** The block at the top of Technical: total suggested marks, when it was checked, Check / Check again. */
export function TechnicalSummary({ te }) {
  const { data, error, starting, start } = te
  if (!data) return null
  const { state, result, running, lastAttempt, busyOther } = data
  const isRunning = state === 'running'
  const outdated = result && (result.freshness === 'outdated' || result.freshness === 'unknown')
  const label = result || state === 'failed' || state === 'interrupted' ? 'Check again' : 'Check documents'
  const c = result?.counts
  return (
    <section className="ev-summary te-summary" aria-label="Suggested marks from company documents">
      <div className="ev-summary-head">
        <div className="ev-summary-title">
          <h3>Suggested marks from company documents</h3>
          <p className="ev-summary-sub">
            {isRunning
              ? <>Checking each scored row against VGIL&rsquo;s documents · {elapsedText(running?.elapsed || 0)} so far. You can leave this page.</>
              : result
                ? <>Checked {formatTimestamp(result.checkedAt)}{result.by ? ` by ${result.by}` : ''}.</>
                : <>Not checked yet. A check reads VGIL&rsquo;s documents and suggests which marks they can earn, with the papers that prove them.</>}
          </p>
        </div>
        <button type="button" className="btn small" onClick={start} disabled={isRunning || starting || Boolean(busyOther)}>
          {isRunning || starting ? <><span className="ev-spinner" aria-hidden="true" />Checking…</> : <><Icon name="search" size={14} />{label}</>}
        </button>
      </div>

      {result && !isRunning && (
        result.marksReliable
          ? <>
              <MarksBar t={result.totals} />
              {!result.totalsComplete && <p className="ev-summary-sub">These totals leave out rows that changed or were added after the check.</p>}
            </>
          : <p className="verify-note ev-note">No marks are suggested for this tender: {result.marksNote || 'its marks table could not be read reliably'}. The papers found are shown in each row.</p>
      )}

      {result && !isRunning && c && (c.person > 0 || c.people_score > 0) && (
        <ul className="ev-counts">
          {c.person > 0 && <li><Dot tone="warn" /><strong>{c.person}</strong> {c.person === 1 ? 'row' : 'rows'}: a person decides</li>}
          {c.people_score > 0 && <li><Dot tone="info" /><strong>{c.people_score}</strong> {c.people_score === 1 ? 'row' : 'rows'} scored by people (presentation, demo, CVs …)</li>}
        </ul>
      )}
      {result && !isRunning && result.minimums.length > 0 && (
        <ul className="te-minimums">
          {result.minimums.map((m, i) => (
            <li key={i}>
              <strong>{m.name || 'Heading'}</strong>: the tender asks at least {f(m.percent)}% ({f(m.need)} of {f(m.max)} marks); {f(m.proven)} proven, at most {f(m.best)} possible.
            </li>
          ))}
        </ul>
      )}
      {result && !isRunning && result.warnings.map((w, i) => <p key={i} className="ev-summary-sub">{w}</p>)}

      {outdated && !isRunning && <p className="verify-note ev-note">The tender changed after this check. Results for changed rows are hidden. Check again to update them.</p>}
      {(state === 'failed' || state === 'interrupted') && lastAttempt?.message && <p className="verify-note ev-note">{lastAttempt.message}</p>}
      {busyOther && !isRunning && <p className="ev-summary-sub">Another check is running for {busyOther.title || 'another tender'}. Check again when it finishes.</p>}
      {error && <p className="verify-note ev-note">{error}</p>}

      <p className="ev-disclaimer">These are suggestions only. &ldquo;Our score&rdquo; stays yours: the app never fills it in, and the suggestions don&rsquo;t change the estimate or the bid decision.</p>
    </section>
  )
}

/** The suggested marks of one row, in the table's own column. */
export function TechnicalCell({ te, node }) {
  const result = te?.data?.result
  if (!result) return null
  if (node.children.length) {
    const ids = []
    const collect = (n) => { if (n.children.length) n.children.forEach(collect); else if (n.id) ids.push(n.id) }
    collect(node)
    const s = sumRows(result.rows, ids)
    if (!s) return <span className="muted">—</span>
    return <span className="te-cell"><strong>{f(s.proven)}</strong>{s.possible > 0 && <span className="te-cell-more">+{f(s.possible)} possible</span>}</span>
  }
  const r = node.id ? result.rows[node.id] : null
  if (!r) return <span className="muted">{result.newIds.includes(node.id) ? 'Not checked' : '—'}</span>
  if (!r.shown) return <span className="te-cell-muted">{r.link === 'duplicate' ? 'Listed twice' : 'Check again'}</span>
  if (r.error) return <span className="te-cell-muted">Not checked</span>
  if (!r.covered) return <span className="te-cell-muted">{r.maxMarks ? 'Person scores' : '—'}</span>
  if (!result.marksReliable) return <span className="te-cell-muted">{r.personDecides ? 'Person decides' : '—'}</span>
  return (
    <span className="te-cell" title={r.personDecides ? 'A person decides: the app may not yet decide this kind of condition' : undefined}>
      <strong>{f(r.proven)}</strong>
      {r.possible > 0 && <span className="te-cell-more">+{f(r.possible)} possible</span>}
      {r.person > 0 && <span className="te-cell-more">{f(r.person)} for a person</span>}
    </span>
  )
}

const UNIT_LABEL = { proven: { label: 'Proven', tone: 'ok' }, possible: { label: 'Possible', tone: 'warn' }, not_counted: { label: 'Not counted', tone: 'muted' } }

/** Inside an opened row: the suggestion, its marks, what was found (with the papers) and what to enclose. */
export function TechnicalDetail({ te, node }) {
  const result = te?.data?.result
  if (!result || !node.id || node.children.length) return null
  const r = result.rows[node.id]
  if (!r || !r.shown) {
    return (
      <div className="ev-detail ev-muted te-detail">
        <span className="field-label">Suggested from company documents</span>
        <p>{r?.link === 'duplicate' ? 'The extraction lists two rows with this code, so no suggestion is shown for either. Check the marks table.'
          : r && !r.shown ? 'The tender changed for this row after the last check. Check again to see a suggestion.' : 'Not checked yet.'}</p>
      </div>
    )
  }
  const s = techSuggestionOf(r)
  const used = new Set(r.units.flatMap((u) => u.evidenceIds))
  const loose = groupProof(r.evidence.filter((e) => !used.has(e.id)))
  const anyLink = r.evidence.some((e) => e.docId)
  return (
    <div className={`ev-detail te-detail tone-${s.tone}`}>
      <div className="ev-detail-head">
        <span className="field-label">Suggested from company documents</span>
        <span className={`ev-verdict tone-${s.tone}`}><Dot tone={s.tone} />{s.label}</span>
      </div>
      <ReadNote text={r.readNote} />
      {r.error ? <p className="ev-reason">This row could not be checked. Check again, or score it yourself.</p> : (
        <>
          {result.marksReliable && (r.maxMarks || 0) > 0 && (
            <MarksBar size="small" t={{ max: r.maxMarks, proven: r.proven, possible: r.possible, person: r.person, notAvailable: r.notAvailable }} />
          )}
          {r.personDecides && r.covered && <PersonDecides kinds={r.kindsNotPassed} />}
          {r.summary && <p className="ev-reason">{r.summary}</p>}
          {r.personReason && (r.person > 0 || !r.covered) && <p className="ev-hint"><strong>For a person to score:</strong> {r.personReason}</p>}
          {r.units.length > 0 && (
            <div className="ev-block">
              <span className="field-label">What was found ({r.units.length})</span>
              <ul className="te-units">
                {r.units.map((u, i) => {
                  const st = UNIT_LABEL[u.status]
                  const groups = groupProof(unitProof(r, u))
                  return (
                    <li key={i} className="te-unit">
                      <div className="te-unit-head">
                        <span className={`ev-verdict small tone-${st.tone}`}><Dot tone={st.tone} />{st.label}</span>
                        <span className="te-unit-name">{u.unit}</span>
                      </div>
                      {u.why.length > 0 && <p className="te-unit-why">{u.why.join(' · ')}</p>}
                      {u.toGet && <p className="te-unit-get"><strong>To enclose:</strong> {u.toGet}</p>}
                      {groups.length > 0 && <ul className="ev-proofs">{groups.map((g) => <ProofGroup key={g.key} g={g} />)}</ul>}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
          {loose.length > 0 && (
            <div className="ev-block">
              <span className="field-label">{r.units.length ? 'Other papers' : 'Proof'} ({loose.length === 1 ? '1 document page' : `${loose.length} document pages`})</span>
              <ul className="ev-proofs">{loose.map((g) => <ProofGroup key={g.key} g={g} />)}</ul>
            </div>
          )}
          {anyLink && <p className="ev-proof-meta">Opens in PMS. Sign in there first.</p>}
          <List label="Also read" items={r.alsoRead} />
          <List label="What to get or enclose" items={r.toGet.filter((t) => !r.units.some((u) => u.toGet === t))} />
          <List label="Open points" items={r.toConfirm} />
        </>
      )}
    </div>
  )
}
