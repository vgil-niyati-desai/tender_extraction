import { countdown, fmtNum, humanize, num } from '../lib/format.js'
import { effectiveStage, stageBadge } from '../lib/desk.js'
import { parseRef } from '../lib/sources.js'
import { AmendedChip, Card, Chip, Icon, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

/** Split "… rule text. (RFP p.14, p.15)" into the text and de-duplicated page refs for source chips. */
function ruleWithRefs(rule, baseFile) {
  const m = String(rule).match(/\s*\(([^()]*\bp\.?\s*\d[^()]*)\)\s*\.?\s*$/i)
  if (!m) return { text: rule, refs: [] }
  const seen = new Set()
  const refs = parseRef(m[1], baseFile).filter((r) => {
    const k = `${r.file || ''}#${r.page}`
    if (seen.has(k)) return false
    seen.add(k)
    return true
  }).map((r) => ({ ...r, label: `p.${r.page}` }))
  return { text: rule.slice(0, m.index).trim(), refs }
}

const PROFILE_IN_KEY_DETAILS = ['reference_no', 'authority', 'location', 'work_location', 'estimated_value', 'contract_duration', 'construction_period']

function factText(f) {
  if (!f) return null
  if (f.display) return String(f.display)
  if (f.value === null || f.value === undefined || f.value === '') return null
  return typeof f.value === 'object' ? null : String(f.value)
}

/** One `.kv` row in "Key details". Value may be a fact (with sources / amendment) or plain content. */
function Detail({ label, fact, children, mono = false }) {
  const text = children ?? factText(fact)
  if (!text && !(fact && typeof fact.value === 'object' && fact.value)) return null
  return (
    <div>
      <dt>{label}</dt>
      <dd className="kd-val">
        <span className={`kd-main ${mono ? 'mono' : ''}`}>
          {text || <Value v={fact.value} />}
          {fact?.hint && <span className="kd-hint"> ≈ {fact.hint}</span>}
        </span>
        {fact?.subject && <AmendedChip subject={fact.subject} />}
        {fact?.amended && fact?.original && (
          <span className="kd-was">was <span className="struck">{fact.original}</span></span>
        )}
        {fact?.sources?.length > 0 && <SourceChips refs={fact.sources} max={2} />}
        {fact?.verifyNote && <p className="verify-note">{fact.verifyNote}</p>}
      </dd>
    </div>
  )
}

function stepState(done, started) {
  if (done) return 'done'
  return started ? 'active' : 'todo'
}

/** "Where this bid stands": the bid-desk pipeline as a vertical stepper, each step linking to its tab. */
function BidStepper() {
  const { view, desk, readiness, sectionHref } = useAnalysis()
  if (!readiness) return null
  const badge = stageBadge(desk)
  const eff = effectiveStage(desk)
  const el = readiness.eligibility
  const tech = readiness.technical
  const decision = desk?.decision?.value || null

  const steps = []
  steps.push({
    key: 'screening',
    title: 'Screening',
    text: eff === 'new' ? 'Not started. Read the brief, dates and documents.' : 'Started. The tender is on the bid desk.',
    state: eff === 'new' ? 'active' : 'done',
    tab: 'overview',
    hideAction: true,
  })
  if (el.total > 0) {
    const parts = [`${el.checked} of ${el.total} bid-stage criteria marked`]
    if (el.meets) parts.push(`${el.meets} met`)
    if (el.notMet) parts.push(`${el.notMet} not met`)
    if (el.needDoc) parts.push(`${el.needDoc} need a document`)
    steps.push({
      key: 'eligibility',
      title: 'Eligibility check',
      text: parts.join(' · '),
      state: stepState(el.checked === el.total, el.checked > 0),
      tab: 'eligibility',
      tone: el.notMet ? 'bad' : el.needDoc ? 'warn' : null,
    })
  }
  if (view.technical.rows > 0) {
    const scored = tech.scoredCount > 0
    let text = scored
      ? `Self-score ${fmtNum(tech.selfScore)}${tech.statedTotal ? ` of ${fmtNum(tech.statedTotal)}` : ''} (${tech.scoredCount} of ${tech.leafCount} items scored)`
      : 'Not scored yet'
    if (tech.minTech !== null) text += ` · minimum to qualify ${fmtNum(tech.minTech)}`
    steps.push({
      key: 'technical',
      title: 'Technical self-score',
      text,
      state: stepState(tech.leafCount > 0 && tech.scoredCount >= tech.leafCount, scored),
      tab: 'technical',
      tone: tech.meetsMin === false ? 'warn' : null,
    })
  }
  steps.push({
    key: 'decision',
    title: 'Bid decision',
    text: decision === 'bid' ? 'Decided to bid.' : decision === 'no_bid' ? 'Decided not to bid.' : `Not decided yet${readiness.blockers.length ? ` · ${readiness.blockers.length} open ${readiness.blockers.length === 1 ? 'blocker' : 'blockers'}` : ''}`,
    state: decision ? 'done' : 'todo',
    tab: 'decision',
    tone: decision === 'no_bid' ? 'bad' : null,
  })
  // The first step not yet done is the one to continue.
  const current = steps.find((s) => s.state !== 'done')
  if (current && current.state === 'todo') current.state = 'active'

  return (
    <Card title="Where this bid stands" sub="VGIL's bid desk for this tender, step by step" actions={<Chip tone={badge.tone}>{badge.label}</Chip>} className="bid-steps-card">
      <ol className="bid-steps">
        {steps.map((s, i) => (
          <li key={s.key} className={`bid-step is-${s.state}`}>
            <span className="bs-mark" aria-hidden="true">
              {s.state === 'done' ? <Icon name="check" size={14} /> : i + 1}
            </span>
            <div className="bs-body">
              <div className="bs-title">{s.title}{s.state === 'done' && <span className="bs-state">Done</span>}</div>
              <div className={`bs-text ${s.tone ? `tone-text-${s.tone}` : ''}`}>{s.text}</div>
            </div>
            {!s.hideAction && (
              <a className={`btn small ${s === current ? 'primary' : ''}`} href={sectionHref(s.tab)}>
                {s === current ? 'Continue' : 'View'}
              </a>
            )}
          </li>
        ))}
      </ol>
    </Card>
  )
}

export default function Overview() {
  const { view, printAll, sectionHref } = useAnalysis()
  const { overview: o, method } = view
  const byKey = (list, key) => list.find((f) => f.key === key)
  const deadline = byKey(view.dates, 'final_submission_date')
  const opening = byKey(view.dates, 'final_bid_open_date')
  const emd = byKey(view.fees, 'emd_amount')
  const tenderFee = byKey(view.fees, 'tender_fee')
  const estVal = byKey(o.profile, 'estimated_value')
  const duration = byKey(o.profile, 'contract_duration') || byKey(o.profile, 'construction_period')
  const loc = byKey(o.profile, 'work_location') || byKey(o.profile, 'location')
  const ref = byKey(o.profile, 'reference_no')
  const auth = byKey(o.profile, 'authority')
  const tw = num(method.technical_weight)
  const fw = num(method.commercial_weight)
  const cd = deadline?.value ? countdown(deadline.value) : null
  const extraProfile = o.profile.filter((f) => !PROFILE_IN_KEY_DETAILS.includes(f.key))
  const locText = loc ? factText(loc) : o.location || null
  const eyebrow = [o.keywords[0], o.authority].filter(Boolean)
  const baseFile = view.documents.base.length === 1 ? view.documents.base[0] : null
  const rule = method.summary_rule ? ruleWithRefs(method.summary_rule, baseFile) : null
  const openingText = opening?.display || opening?.value || opening?.original || null

  const pills = [
    deadline?.value && { label: 'Deadline', value: deadline.value, sub: cd?.text },
    emd && factText(emd) && { label: 'EMD', value: factText(emd) },
    (o.methodLine || method.type) && { label: 'Method', value: o.methodLine || method.type },
    estVal && factText(estVal) && { label: 'Est. value', value: factText(estVal) },
  ].filter(Boolean)

  return (
    <div className="section">
      <Lead>What this tender asks for, where VGIL&apos;s bid stands, and the facts that decide whether to bid.</Lead>

      <section className="brief-card">
        {eyebrow.length > 0 && <div className="brief-eyebrow">{eyebrow.join(' · ')}</div>}
        <h2 className="brief-title">{view.title}</h2>
        {o.summary && <p className="brief-about">{o.summary}</p>}
        {pills.length > 0 && (
          <div className="brief-facts">
            {pills.map((p) => (
              <div key={p.label} className="brief-fact">
                <span className="field-label">{p.label}</span>
                <span className="bf-value">{p.value}</span>
                {p.sub && <span className="bf-sub">{p.sub}</span>}
              </div>
            ))}
            {!printAll && <a className="brief-more" href={sectionHref('dates')}>All dates &amp; fees →</a>}
          </div>
        )}
      </section>

      <div className="overview-grid">
        {!printAll && <BidStepper />}

        <Card title="Key details" className="key-details">
          <dl className="kv">
            <Detail label="Tender reference" fact={ref} mono>{!ref && o.reference ? o.reference : undefined}</Detail>
            <Detail label="Issued by" fact={auth}>{!auth && o.authority ? o.authority : undefined}</Detail>
            <Detail label="Location" fact={loc}>{locText || undefined}</Detail>
            <Detail label="Submission deadline" fact={deadline} />
            <Detail label="Bid opening" fact={opening}>{openingText || undefined}</Detail>
            <Detail label="Estimated value" fact={estVal} />
            <Detail label="EMD (bid security)" fact={emd} />
            <Detail label="Tender fee" fact={tenderFee} />
            <Detail label="Evaluation method">{o.methodLine || method.type || undefined}</Detail>
            <Detail label="Contract duration" fact={duration} />
            {method.min_technical_score != null && (
              <Detail label="Minimum technical score">
                {`${fmtNum(method.min_technical_score)}${method.total_technical_marks ? ` of ${fmtNum(method.total_technical_marks)}` : ''}`}
              </Detail>
            )}
            {extraProfile.map((f) => <Detail key={f.key} label={f.label} fact={f} />)}
          </dl>
        </Card>
      </div>

      <div className="two-col">
        <Card title="About this tender">
          {o.scope && o.scope !== o.summary ? (
            <div className="about-block">
              <h4 className="field-label">Scope of work</h4>
              <p className="about-text">{o.scope}</p>
            </div>
          ) : o.summary ? <p className="about-text">{o.summary}</p> : <p className="muted">No summary was extracted.</p>}
          {o.keywords.length > 0 && (
            <p className="about-tags">
              {o.keywords.map((k, i) => <span key={k}>{i > 0 && <span className="sep" aria-hidden="true">·</span>}{k}</span>)}
            </p>
          )}
        </Card>

        <Card title="How bids are evaluated" className="eval-card">
          <dl className="kv">
            <div>
              <dt>Method</dt>
              <dd>
                <strong>{method.type || 'Not stated'}</strong>
                {method.price_basis && method.price_basis !== 'not_stated' && (
                  <span className="muted"> · prices {humanize(method.price_basis).toLowerCase()}</span>
                )}
              </dd>
            </div>
            {tw !== null && fw !== null && (
              <div>
                <dt>Weights</dt>
                <dd>
                  <div className="weight-split">
                    <div className="ws-labels">
                      <span>Technical <span className="num">{Math.round(tw * 100)}%</span></span>
                      <span>Financial <span className="num">{Math.round(fw * 100)}%</span></span>
                    </div>
                    <div className="ws-bar" aria-hidden="true">
                      <span className="w-tech" style={{ flexGrow: Math.max(tw, 0.01) }} />
                      <span className="w-fin" style={{ flexGrow: Math.max(fw, 0.01) }} />
                    </div>
                  </div>
                </dd>
              </div>
            )}
            {method.min_technical_score != null && (
              <div>
                <dt>Minimum technical score</dt>
                <dd className="num strong">{fmtNum(method.min_technical_score)}{method.total_technical_marks ? ` of ${fmtNum(method.total_technical_marks)}` : ''}</dd>
              </div>
            )}
            {method.normalize_technical != null && (
              <div><dt>Technical scores normalised</dt><dd>{method.normalize_technical ? 'Yes' : 'No'}</dd></div>
            )}
            {method.commercial_formula && (
              <div><dt>Financial score formula</dt><dd><code>{method.commercial_formula}</code></dd></div>
            )}
            {method.score_decimals != null && (
              <div><dt>Score rounding</dt><dd>{method.score_decimals} decimals</dd></div>
            )}
          </dl>
          {Array.isArray(method.envelopes) && method.envelopes.length > 0 && (
            <div className="about-block">
              <h4 className="field-label">Envelopes</h4>
              <ol className="stepper">
                {method.envelopes.map((e, i) => (
                  <li key={i}>
                    <span className="step-n">{i + 1}</span>
                    <div>
                      <strong>{e?.name || `Envelope ${i + 1}`}</strong>
                      {e?.gate && <> <Chip tone="muted">{e.gate}</Chip></>}
                      {e?.contents && <p className="step-text">{e.contents}</p>}
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          )}
          {Array.isArray(method.stages) && method.stages.length > 0 && (
            <div className="about-block">
              <h4 className="field-label">Evaluation stages</h4>
              <ol className="stepper">
                {method.stages.map((s, i) => (
                  <li key={i}>
                    <span className="step-n">{i + 1}</span>
                    <div><strong>{s?.name}</strong>{s?.timing && <span className="muted"> · {s.timing}</span>}</div>
                  </li>
                ))}
              </ol>
            </div>
          )}
          {method.summary_rule && (
            <div className="about-block">
              <h4 className="field-label">Evaluation rule</h4>
              <p className="about-text">{rule.text}</p>
              {rule.refs.length > 0 && <div className="rule-src"><SourceChips refs={rule.refs} max={4} /></div>}
            </div>
          )}
        </Card>
      </div>

      {o.otherMeta.length > 0 && (
        <Card title="Other tender details">
          <dl className="kv">
            {o.otherMeta.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}
          </dl>
        </Card>
      )}
      {o.lots.length > 0 && (
        <Card title="Lots" count={o.lots.length}><Value v={o.lots} /></Card>
      )}
    </div>
  )
}
