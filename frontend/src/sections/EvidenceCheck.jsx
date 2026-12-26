// Suggested results from VGIL's own documents, shown beside (never instead of) the team's marking.
import { formatTimestamp } from '../lib/desk.js'
import { SUGGESTION, checkCue, elapsedText, groupProof, needsCheck, readableFile, suggestionOf } from '../lib/evidence.js'
import { Icon } from '../components/ui.jsx'

const COUNT_ORDER = [
  ['meets', SUGGESTION.Meets],
  ['partial', SUGGESTION['Partially Meets']],
  ['not_met', SUGGESTION['Does Not Meet']],
  ['unverified', SUGGESTION['Unable to Verify']],
  ['declaration', SUGGESTION.declaration],
  ['person', SUGGESTION.person],
]

// "0 meets / 0 does not meet" reads like an answer: the three answers show only when their count is above 0 (a kind that opens later
// shows its count as soon as there is one). With nothing left to count, there is no list.
const ANSWER_COUNTS = new Set(['meets', 'partial', 'not_met'])
const shownCounts = (counts) => {
  const left = COUNT_ORDER.filter(([k]) => !(ANSWER_COUNTS.has(k) && !counts[k]))
  return left.some(([k]) => counts[k] > 0) ? left : []
}

function Dot({ tone }) {
  return <span className={`ev-dot tone-${tone}`} aria-hidden="true" />
}

/** The compact block at the top of Eligibility: counts, when it was checked, and Check / Check again. */
export function EvidenceSummary({ ev }) {
  const { data, error, starting, start } = ev
  if (!data) return null
  const { state, result, running, lastAttempt, busyOther } = data
  const isRunning = state === 'running'
  const outdated = result && (result.freshness === 'outdated' || result.freshness === 'unknown')
  const disabled = isRunning || starting || Boolean(busyOther)
  const label = result || state === 'failed' || state === 'interrupted' ? 'Check again' : 'Check documents'

  return (
    <section className="ev-summary" aria-label="Suggestions from company documents">
      <div className="ev-summary-head">
        <div className="ev-summary-title">
          <h3>Suggestions from company documents</h3>
          <p className="ev-summary-sub">
            {isRunning
              ? <>Checking each requirement against VGIL&rsquo;s documents · {elapsedText(running?.elapsed || 0)} so far. You can leave this page.</>
              : result
                ? <>Checked {formatTimestamp(result.checkedAt)}{result.by ? ` by ${result.by}` : ''}.</>
                : <>Not checked yet. A check reads VGIL&rsquo;s documents and suggests whether each bid-stage requirement is met, with the proof.</>}
          </p>
        </div>
        <button type="button" className="btn small" onClick={start} disabled={disabled}>
          {isRunning || starting ? <><span className="ev-spinner" aria-hidden="true" />Checking…</> : <><Icon name="search" size={14} />{label}</>}
        </button>
      </div>

      {result && !isRunning && shownCounts(result.counts).length > 0 && (
        <ul className="ev-counts">
          {shownCounts(result.counts).map(([k, meta]) => (
            <li key={k}><Dot tone={meta.tone} /><strong>{result.counts[k] || 0}</strong> {meta.label.toLowerCase()}</li>
          ))}
        </ul>
      )}

      {outdated && !isRunning && (
        <p className="verify-note ev-note">The tender changed after this check. Results for changed requirements are hidden. Check again to update them.</p>
      )}
      {(state === 'failed' || state === 'interrupted') && lastAttempt?.message && (
        <p className="verify-note ev-note">{lastAttempt.message}</p>
      )}
      {busyOther && !isRunning && (
        <p className="ev-summary-sub">Another check is running for {busyOther.title || 'another tender'}. Check again when it finishes.</p>
      )}
      {error && <p className="verify-note ev-note">{error}</p>}

      <p className="ev-disclaimer">These are suggestions only. Confirm each one before you mark the requirement; they don&rsquo;t change your marking or the bid decision.</p>
    </section>
  )
}

/** The small cue on a collapsed requirement row. */
export function EvidenceTag({ ev, row }) {
  const result = ev?.data?.result
  if (!result) return null
  if (row.stage !== 'bid') return <span className="ev-tag tone-muted">Not checked</span>
  const c = result.criteria[row.id]
  if (!c) return result.newIds.includes(row.id) ? <span className="ev-tag tone-muted">Not checked</span> : null
  if (!c.shown) return <span className="ev-tag tone-muted">Tender changed, check again</span>
  const s = suggestionOf(c)
  return (
    <span className={`ev-tag tone-${s.tone}`} title="Suggested from company documents. Confirm before marking.">
      <Dot tone={s.tone} />Suggested: {s.short}{c.notDone?.length > 0 ? ', check not finished: run again' : c.notChecked?.length > 0 && ', not all checked'}
      {needsCheck(c) && <span className="ev-check">Check this</span>}
    </span>
  )
}

/** The extraction warnings stored on the job, at the top of Eligibility and Technical. */
export function ReadWarnings({ warnings = [] }) {
  if (!warnings.length) return null
  return (
    <section className="read-warn" role="note" aria-label="Warnings from reading the tender">
      <p className="read-warn-title"><Icon name="alert" size={15} />The tender may not have been read completely</p>
      <ul className="read-warn-list">{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
      <p className="read-warn-sub">Suggestions below rest on what was read. Check the tender itself where these warnings point.</p>
    </section>
  )
}

/** The note on every suggestion while the job has an extraction warning. */
export function ReadNote({ text }) {
  return text ? <p className="ev-read-note"><Icon name="alert" size={13} />{text}</p> : null
}

/** Why a person decides this row: the app may not yet decide this kind of condition. The hint (off by default) sorts the work, never an answer. */
export function PersonDecides({ kinds = [], hint = '' }) {
  return (
    <div className="ev-person">
      <p className="ev-person-line">
        <strong>A person decides.</strong>{' '}
        {kinds.length > 0
          ? <>The app may not yet decide this kind of condition ({kinds.join('; ')}). The papers it found are below, with what each shows and what is missing.</>
          : <>The papers found do not settle everything. Read them below and decide.</>}
      </p>
      {hint && <p className="ev-person-hint">{hint}</p>}
    </div>
  )
}

/** One document page: its name, type, page and date once, then each quote (verbatim) with any extra fact. */
export function ProofGroup({ g }) {
  const where = [g.type, g.page ? `page ${g.page}` : '', g.date].filter(Boolean).join(' · ')
  return (
    <li className="ev-proof">
      <div className="ev-proof-head">
        <span className="ev-file" title={g.file}><Icon name="doc" size={13} />{readableFile(g.file)}</span>
        {where && <span className="ev-proof-meta">{where}</span>}
        {g.link && (
          <a className="btn small ev-open" href={g.link} target="_blank" rel="noopener noreferrer" title={`Open ${g.file} in PMS`}>
            <Icon name="external" size={13} />View document
          </a>
        )}
      </div>
      {(g.project || g.client) && <p className="ev-proof-meta">{[g.project, g.client].filter(Boolean).join(' · ')}</p>}
      {g.items.map((it, i) => (
        <div key={it.id || i} className="ev-proof-item">
          {it.quote && <blockquote className="ev-quote">{it.quote}</blockquote>}
          {it.fact && <p className="ev-fact">{it.fact}</p>}
        </div>
      ))}
      {g.template === 'template' && <p className="ev-proof-warn">Looks like an unfilled template; a signed copy is not confirmed.</p>}
    </li>
  )
}

export function List({ label, items }) {
  if (!items?.length) return null
  return (
    <div className="ev-block">
      <span className="field-label">{label}</span>
      <ul className="ev-list">{items.map((t, i) => <li key={i}>{t}</li>)}</ul>
    </div>
  )
}

/** The suggestion inside an opened requirement: verdict, reason, parts, proof, what is missing, what to do. */
export function EvidenceDetail({ ev, row }) {
  const result = ev?.data?.result
  if (!result) return null
  if (row.stage !== 'bid') {
    return <div className="ev-detail ev-muted"><span className="field-label">Suggested from company documents</span><p>Not checked. Only bid-stage requirements are checked.</p></div>
  }
  const c = result.criteria[row.id]
  if (!c || !c.shown) {
    return (
      <div className="ev-detail ev-muted">
        <span className="field-label">Suggested from company documents</span>
        <p>{c && !c.shown ? 'The tender changed for this requirement after the last check. Check again to see a suggestion.' : 'Not checked yet.'}</p>
      </div>
    )
  }
  const s = suggestionOf(c)
  const declaration = c.basis === 'declaration'
  const evidence = c.evidence
  const groups = groupProof(evidence)
  const multi = c.parts.length > 1
  const reasons = [...new Set([...c.review_reasons, ...c.parts.flatMap((p) => p.needs_review)])]

  return (
    <div className={`ev-detail tone-${s.tone}`}>
      <div className="ev-detail-head">
        <span className="field-label">Suggested from company documents</span>
        <span className={`ev-verdict tone-${s.tone}`}><Dot tone={s.tone} />{s.label}</span>
      </div>
      <ReadNote text={c.readNote} />
      {c.error ? (
        <p className="ev-reason">This requirement could not be checked. Check again, or mark it yourself.</p>
      ) : (
        <>
          {c.notDone?.length > 0 && (
            <p className="ev-reason ev-not-checked"><strong>The check could not be done. Run it again:</strong> {c.notDone.map((w) => `“${w}”`).join(', ')}</p>
          )}
          {c.notChecked?.length > 0 && (
            <p className="ev-reason ev-not-checked"><strong>Not checked:</strong> {c.notChecked.map((w) => `“${w}”`).join(', ')}</p>
          )}
          {(declaration || (c.explanation && !multi)) && <p className="ev-reason">{declaration ? 'You provide this as a declaration or form with the bid.' : c.explanation}</p>}
          {c.personDecides && !declaration && <PersonDecides kinds={c.kindsNotPassed} hint={c.hint} />}
          {needsCheck(c) && (!c.personDecides || checkCue(c, reasons)) && (
            <p className="verify-note ev-note"><strong>Check this.</strong> {checkCue(c, reasons)}</p>
          )}
          {c.verdict === 'Unable to Verify' && !declaration && !c.personDecides && (
            <p className="ev-hint">No proof was found in the company documents yet. That is not a failure: add or point to the document, or mark it yourself.</p>
          )}
          {multi && (
            <div className="ev-block">
              <span className="field-label">Parts</span>
              <ul className={`ev-parts ${c.personDecides ? 'no-label' : ''}`}>
                {c.parts.map((p, i) => {
                  const ps = p.unchecked ? SUGGESTION.unchecked : (SUGGESTION[p.verdict] || SUGGESTION['Unable to Verify'])
                  return (
                    <li key={i}>
                      {/* a person decides the row: its parts carry no answer label either (review D4) */}
                      {(!c.personDecides || p.unchecked) && <span className={`ev-verdict small tone-${ps.tone}`}><Dot tone={ps.tone} />{ps.short}</span>}
                      <span className="ev-part-name">{p.part}</span>
                      {p.explanation && <p className="ev-part-why">{p.explanation}</p>}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
          {evidence.length > 0 && (
            <div className="ev-block">
              <span className="field-label">Proof ({groups.length === 1 ? '1 document page' : `${groups.length} document pages`})</span>
              <ul className="ev-proofs">{groups.map((g) => <ProofGroup key={g.key} g={g} />)}</ul>
              {groups.some((g) => g.link) && <p className="ev-proof-meta">Opens in PMS. Sign in there first.</p>}
            </div>
          )}
          <List label="Also read" items={c.alsoRead} />
          <List label="What is missing" items={c.gaps} />
          <List label="What to do" items={[...c.fixable, ...c.actions, ...c.parts.flatMap((p) => p.actions)].filter((t, i, a) => a.indexOf(t) === i)} />
        </>
      )}
    </div>
  )
}
