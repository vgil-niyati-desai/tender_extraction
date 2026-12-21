import { useState } from 'react'
import { countdown, fmtNum, humanize, num } from '../lib/format.js'
import { attentionItems } from '../lib/bid.js'
import { factShort, tenderShort } from '../lib/display.js'
import { attentionLine, plainValue, thresholdLines } from '../lib/glance.js'
import BidStage from '../components/BidStage.jsx'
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

/**
 * A value in a label → value list: the short form when there is one (display.json, else the value itself), with the
 * full text one click away ("Full text"). A long value without a short form shows 2 lines and "Show more". Print: full.
 */
function ShortText({ full, short }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(false)
  const s = short && short !== full ? short : ''
  const long = !s && full.length > 90
  if (printAll || (!s && !long)) return full
  return (
    <span className="kd-short">
      {s ? (open ? full : s) : <span className={open ? '' : 'clamp-2'}>{full}</span>}
      <button type="button" className="action-link kd-more" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? 'Show less' : 'Show more'}
      </button>
    </span>
  )
}

/** One `.kv` row in "Key details". Value may be a fact (with sources / amendment) or plain content. */
function Detail({ label, fact, children, mono = false, short = '' }) {
  const { display } = useAnalysis()
  const raw = children ?? factText(fact)
  if (!raw && !(fact && typeof fact.value === 'object' && fact.value)) return null
  const text = raw ? plainValue(raw) : raw
  const shortText = short || (fact?.key && text ? factShort(display, fact.key, text) : '')
  return (
    <div>
      <dt>{label}</dt>
      <dd className="kd-val">
        <span className={`kd-main ${mono ? 'mono' : ''}`}>
          {text ? <ShortText full={text} short={shortText} /> : <Value v={fact.value} />}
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

/** "Bid at a glance": the bid-stage thresholds as amended, what needs attention, and the money and scope. */
function BidGlance({ deadline, cd, emd, tenderFee, procFee, estVal, duration, methodText, minTech }) {
  const { view, desk, display, sectionHref, printAll } = useAnalysis()
  const thresholds = thresholdLines(view, display)
  const attention = attentionItems(view, desk)
  const money = [
    deadline && factText(deadline) && { key: 'deadline', factKey: deadline.key, label: 'Submission deadline', value: factText(deadline), sub: cd?.text, amended: Boolean(deadline.subject || deadline.amended) },
    { key: 'estimated_value', factKey: estVal?.key, label: 'Estimated value', value: estVal && factText(estVal) ? factText(estVal) : null, empty: 'Not stated in the tender' },
    emd && factText(emd) && { key: 'emd', factKey: emd.key, label: 'EMD (bid security)', value: factText(emd), amended: Boolean(emd.subject) },
    tenderFee && factText(tenderFee) && { key: 'tender_fee', factKey: tenderFee.key, label: 'Tender fee', value: factText(tenderFee), amended: Boolean(tenderFee.subject) },
    procFee && factText(procFee) && { key: 'processing_fee', factKey: procFee.key, label: procFee.label || 'Processing fee', value: factText(procFee), amended: Boolean(procFee.subject), sub: procFee.possibleDuplicate ? 'Same amount as the tender fee; may not be separate' : null },
    duration && factText(duration) && { key: 'duration', factKey: duration.key, label: duration.label || 'Contract duration', value: factText(duration) },
    methodText && { key: 'method', label: 'Evaluation method', value: methodText },
    minTech && { key: 'min_tech', label: 'Minimum technical score', value: minTech },
  ].filter(Boolean)

  return (
    <div className="glance" aria-label="Bid at a glance">
      <div className="glance-col">
        <h3 className="glance-head">Qualification thresholds</h3>
        {thresholds.length === 0 ? (
          <p className="glance-empty">No numeric bid-stage thresholds. <a href={sectionHref('eligibility')}>See eligibility</a></p>
        ) : (
          <ul className="glance-list gl-thresholds">
            {thresholds.map((t) => (
              <li key={t.id} className={`gl-threshold ${t.repeatLabel ? 'is-repeat' : ''}`}>
                <a className="gl-line" href={sectionHref('eligibility', t.id)} title={t.full}>
                  <span className="gl-label">{t.repeatLabel ? <span className="sr-only">{t.label}</span> : t.label}</span>
                  <span className="gl-value">
                    {t.value}
                    {t.amended && <span className="gl-amended">Amended</span>}
                  </span>
                </a>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="glance-col">
        <h3 className="glance-head">Needs attention</h3>
        {attention.length === 0 ? (
          <p className="glance-empty">Nothing flagged in the tender.</p>
        ) : (
          <ul className="glance-list gl-attention">
            {attention.map((a) => (
              <li key={a.key} className={`gl-att tone-${a.tone}`}>
                <span className="gl-dot" aria-hidden="true" />
                <a href={sectionHref(a.section, a.focus)} title={a.text}>{attentionLine(a, view)}</a>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="glance-col glance-money">
        <h3 className="glance-head">
          Deadline, money and scope
          {!printAll && <a className="action-link brief-more" href={sectionHref('dates')}>All dates &amp; fees<Icon name="arrow" size={14} /></a>}
        </h3>
        <dl className="gl-facts">
          {money.map((m) => {
            const short = m.value && m.factKey ? factShort(display, m.factKey, m.value) || m.value : m.value || ''
            return (
            <div key={m.key}>
              <dt>{m.label}</dt>
              <dd>
                {m.value
                  ? <span className={`gl-fact ${printAll ? '' : 'clamp-2'}`} title={short !== m.value || m.value.length > 60 ? m.value : undefined}>{printAll ? m.value : short}</span>
                  : <span className="gl-none">{m.empty}</span>}
                {m.amended && <span className="gl-amended">Amended</span>}
                {m.sub && <span className="gl-sub">{m.sub}</span>}
              </dd>
            </div>
            )
          })}
        </dl>
      </div>
    </div>
  )
}

export default function Overview() {
  const { view, display, printAll } = useAnalysis()
  const { overview: o, method } = view
  const short = tenderShort(display, view.title, o.authority)
  // display.json's short title, as a subtitle only (the header keeps the full title)
  const titleShort = short.title && short.title !== view.title ? short.title : null
  const byKey = (list, key) => list.find((f) => f.key === key)
  const deadline = byKey(view.dates, 'final_submission_date')
  const opening = byKey(view.dates, 'final_bid_open_date')
  const emd = byKey(view.fees, 'emd_amount')
  const tenderFee = byKey(view.fees, 'tender_fee')
  const procFee = view.fees.find((f) => f.key === 'tender_processing_fee' || f.key === 'processing_fee')
  const estVal = byKey(o.profile, 'estimated_value') || byKey(view.fees, 'estimated_value')
  const duration = byKey(o.profile, 'contract_duration') || byKey(o.profile, 'construction_period')
  const loc = byKey(o.profile, 'work_location') || byKey(o.profile, 'location')
  const ref = byKey(o.profile, 'reference_no')
  const auth = byKey(o.profile, 'authority')
  const tw = num(method.technical_weight)
  const fw = num(method.commercial_weight)
  const cd = deadline?.value ? countdown(deadline.value) : null
  const extraProfile = o.profile.filter((f) => !PROFILE_IN_KEY_DETAILS.includes(f.key) || (f.key === 'construction_period' && duration?.key !== 'construction_period'))
  const locText = loc ? factText(loc) : o.location || null
  const eyebrow = [o.keywords[0], short.authority].filter(Boolean)
  const baseFile = view.documents.base.length === 1 ? view.documents.base[0] : null
  const rule = method.summary_rule ? ruleWithRefs(method.summary_rule, baseFile) : null
  const openingText = opening?.display || opening?.value || opening?.original || null
  const minTech = method.min_technical_score != null
    ? `${fmtNum(method.min_technical_score)}${method.total_technical_marks ? ` of ${fmtNum(method.total_technical_marks)}` : ''}`
    : null
  const scope = o.scope && o.scope !== o.summary ? o.scope : null
  const hasFlow = (Array.isArray(method.envelopes) && method.envelopes.length > 0) || (Array.isArray(method.stages) && method.stages.length > 0) || Boolean(method.summary_rule)

  return (
    <div className="section">
      <Lead>What this tender asks for, where VGIL&apos;s bid stands, and the facts that decide whether to bid.</Lead>

      <section className="brief-card">
        {eyebrow.length > 0 && <div className="brief-eyebrow">{eyebrow.join(' · ')}</div>}
        <h2 className="brief-title">{view.title}</h2>
        {titleShort && !printAll && <p className="brief-sub">{titleShort}</p>}
        {o.summary && <p className="brief-about">{o.summary}</p>}
        <BidGlance
          deadline={deadline} cd={cd} emd={emd} tenderFee={tenderFee} procFee={procFee} estVal={estVal}
          duration={duration} methodText={o.methodLine || method.type || null} minTech={minTech}
        />
      </section>

      <div className="overview-grid">
        {!printAll && <BidStage />}

        <Card title="Key details" className="key-details">
          {scope && (
            <div className="about-block kd-scope">
              <h4 className="field-label">Scope of work</h4>
              <p className="about-text">{scope}</p>
            </div>
          )}
          {!o.summary && !scope && <p className="muted kd-scope">No summary was extracted.</p>}
          <dl className="kv">
            <Detail label="Tender reference" fact={ref} mono>{!ref && o.reference ? o.reference : undefined}</Detail>
            <Detail label="Issued by" fact={auth} short={short.authority !== (factText(auth) || o.authority) ? short.authority : ''}>{!auth && o.authority ? o.authority : undefined}</Detail>
            <Detail label="Location" fact={loc}>{locText || undefined}</Detail>
            <Detail label="Bid opening" fact={opening}>{openingText || undefined}</Detail>
            <Detail label={duration?.label || 'Contract duration'} fact={duration} />
            {extraProfile.map((f) => <Detail key={f.key} label={f.label} fact={f} />)}
          </dl>
          {o.keywords.length > 0 && (
            <p className="about-tags">
              {o.keywords.map((k, i) => <span key={k}>{i > 0 && <span className="sep" aria-hidden="true">·</span>}{k}</span>)}
            </p>
          )}
        </Card>
      </div>

      <div className={`eval-wrap ${hasFlow ? 'has-flow' : ''}`}>
        <Card title="How bids are evaluated" className="eval-card">
          <div className="eval-split">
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
          {hasFlow && (
          <div className="eval-flow">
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
          </div>
          )}
          </div>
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
