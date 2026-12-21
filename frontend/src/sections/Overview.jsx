import { fmtNum, humanize, num, ROLE_LABELS } from '../lib/format.js'
import { shortFile } from '../lib/sources.js'
import { AmendedChip, Chip, ConfidenceMark, Icon, Panel, SectionHead, SourceButton, useAnalysis, Value } from '../components/ui.jsx'

function FactValue({ f }) {
  if (!f) return <span className="muted">Not stated</span>
  return (
    <>
      <span className="fact-value">{f.display || (typeof f.value === 'object' ? <Value v={f.value} /> : String(f.value))}</span>
      {f.hint && <span className="hint">≈ {f.hint}</span>}
    </>
  )
}

function KeyFact({ label, f, icon, children }) {
  return (
    <div className="key-fact">
      <span className="kf-label">{icon && <Icon name={icon} size={14} />}{label}</span>
      <div className="kf-value">{children || <FactValue f={f} />}</div>
      {f && (f.subject || f.confidence?.status === 'review') && (
        <div className="kf-flags">
          {f.subject && <AmendedChip subject={f.subject} compact />}
          {f.confidence?.status === 'review' && <ConfidenceMark confidence={f.confidence} compact />}
        </div>
      )}
    </div>
  )
}

function Glance({ icon, title, value, detail, section, warn }) {
  const { sectionHref } = useAnalysis()
  return (
    <a className={`glance-card ${warn ? 'warn' : ''}`} href={sectionHref(section)}>
      <span className="gc-icon"><Icon name={icon} size={18} /></span>
      <span className="gc-body"><span className="gc-title">{title}</span><span className="gc-value num">{value}</span><span className="gc-detail">{detail}</span></span>
      <Icon name="chevron" size={16} className="gc-go" />
    </a>
  )
}

function ConfidenceBars({ conf }) {
  const rows = [['tender_details', 'Tender details'], ['evaluation_method', 'Evaluation method'], ['eligibility', 'Eligibility'],
    ['technical', 'Technical'], ['amendments', 'Amendments']]
  return (
    <div className="conf-bars">
      {rows.map(([k, label]) => {
        const c = conf[k] || { verified: 0, review: 0 }
        const total = c.verified + c.review
        if (!total) return null
        return (
          <div key={k} className="conf-bar">
            <span className="cb-label">{label}</span>
            <span className="cb-track" title={`${c.verified} verified, ${c.review} to review`}>
              <span className="cb-ok" style={{ width: `${(c.verified / total) * 100}%` }} />
              <span className="cb-review" style={{ width: `${(c.review / total) * 100}%` }} />
            </span>
            <span className="cb-num num">{c.verified}/{total}{c.review > 0 && <span className="warn-text"> · {c.review} review</span>}</span>
          </div>
        )
      })}
    </div>
  )
}

export default function Overview() {
  const { view } = useAnalysis()
  const { overview: o, method, eligibility, technical, amendments: am, review } = view
  const byKey = (list, key) => list.find((f) => f.key === key)
  const deadline = byKey(view.dates, 'final_submission_date')
  const opening = byKey(view.dates, 'final_bid_open_date')
  const tw = num(method.technical_weight)
  const fw = num(method.commercial_weight)
  const bidRows = eligibility.stageCounts.bid || 0
  return (
    <div className="section">
      <SectionHead icon="grid" title="Overview" subtitle="The tender at a glance: who is buying what, the deadlines and fees, how bids are evaluated, and what has changed since it was issued." />

      <div className="key-facts">
        <KeyFact label="Reference number" icon="doc" f={byKey(o.profile, 'reference_no')} />
        <KeyFact label="Department / authority" icon="home" f={byKey(o.profile, 'authority')} />
        <KeyFact label="Estimated value" icon="rupee" f={byKey(o.profile, 'estimated_value')} />
        <KeyFact label="Submission deadline" icon="clock" f={deadline}>
          {deadline?.value ? <><span className="fact-value">{deadline.value}</span>{deadline.amended && <span className="was">was {deadline.original}</span>}</> : null}
        </KeyFact>
        <KeyFact label="Bid opening" icon="calendar" f={opening}>
          {opening?.value ? <><span className="fact-value">{opening.value}</span>{opening.amended && <span className="was">was {opening.original}</span>}</>
            : opening?.original ? <><span className="fact-value">{opening.original}</span><span className="small muted">original date; no final date stated</span></> : null}
        </KeyFact>
        <KeyFact label="Evaluation method" icon="scale" f={method.type ? { value: o.methodLine || method.type, confidence: null } : null} />
        <KeyFact label="EMD" icon="shield" f={byKey(view.fees, 'emd_amount')} />
        <KeyFact label="Tender fee" icon="rupee" f={byKey(view.fees, 'tender_fee')} />
        <KeyFact label="Contract duration" icon="clock" f={byKey(o.profile, 'contract_duration') || byKey(o.profile, 'construction_period')} />
        <KeyFact label="Location" icon="home" f={byKey(o.profile, 'work_location') || byKey(o.profile, 'location')} />
      </div>

      <div className="glance-cards">
        <Glance icon="shield" section="eligibility" title="Eligibility" value={bidRows}
          detail={`bid-stage conditions · ${eligibility.total} requirements in all`} />
        <Glance icon="scale" section="technical" title="Technical evaluation" value={technical.rows ? `${fmtNum(technical.totals.computed)} marks` : 'None'}
          detail={technical.rows ? `${technical.totals.criteria} criteria · ${technical.totals.leaves} scored items` : 'no technical scoring'}
          warn={technical.totals.totalMismatch || technical.totals.mismatches.length > 0} />
        <Glance icon="history" section="amendments" title="Amendments" value={am.changes.length}
          detail={`changes in ${am.docs.length} ${am.docs.length === 1 ? 'document' : 'documents'} · ${am.subjects.length} items changed`} />
        <Glance icon="flag" section="review" title="Review items" value={review.count}
          detail={`${review.total.verified} verified · ${review.ambiguities.length} ambiguities`} warn={review.count > 0} />
      </div>

      {view.extractionWarning && <p className="notice"><Icon name="alert" size={14} />Extraction warning: {view.extractionWarning}</p>}

      <div className="two-col">
        <Panel title="About this tender">
          {o.summary ? <p className="lead">{o.summary}</p> : <p className="muted">No summary was extracted.</p>}
          {o.scope && o.scope !== o.summary && <><h4 className="sub-head">Scope</h4><p>{o.scope}</p></>}
          {o.keywords.length > 0 && <div className="inline-list">{o.keywords.map((k) => <span key={k} className="tag">{k}</span>)}</div>}
          {o.profile.filter((f) => !['reference_no', 'authority', 'estimated_value', 'contract_duration', 'location', 'work_location'].includes(f.key)).length > 0 && (
            <dl className="kv">
              {o.profile.filter((f) => !['reference_no', 'authority', 'estimated_value', 'location', 'work_location'].includes(f.key)).map((f) => (
                <div key={f.key}><dt>{f.label}</dt><dd><FactValue f={f} /> <SourceButton refs={f.sources} compact /></dd></div>
              ))}
            </dl>
          )}
        </Panel>

        <Panel title="How bids are evaluated">
          <dl className="kv">
            <div><dt>Method</dt><dd><strong>{method.type || 'Not stated'}</strong>{method.price_basis && method.price_basis !== 'not_stated' && <span className="muted"> · prices {humanize(method.price_basis).toLowerCase()}</span>}</dd></div>
            {tw !== null && fw !== null && (
              <div><dt>Weights</dt><dd>
                <div className="weight-bar"><span className="w-tech" style={{ width: `${tw * 100}%` }}>Technical {Math.round(tw * 100)}%</span><span className="w-fin" style={{ width: `${fw * 100}%` }}>Financial {Math.round(fw * 100)}%</span></div>
              </dd></div>
            )}
            {method.min_technical_score !== null && method.min_technical_score !== undefined && <div><dt>Minimum technical score</dt><dd className="num">{fmtNum(method.min_technical_score)}{method.total_technical_marks ? ` of ${fmtNum(method.total_technical_marks)}` : ''}</dd></div>}
            {method.normalize_technical !== null && method.normalize_technical !== undefined && <div><dt>Technical scores normalised</dt><dd>{method.normalize_technical ? 'Yes' : 'No'}</dd></div>}
            {method.commercial_formula && <div><dt>Financial score</dt><dd><code>{method.commercial_formula}</code></dd></div>}
            {method.score_decimals !== null && method.score_decimals !== undefined && <div><dt>Rounding</dt><dd>{method.score_decimals} decimals</dd></div>}
          </dl>
          {Array.isArray(method.envelopes) && method.envelopes.length > 0 && (
            <>
              <h4 className="sub-head">Envelopes</h4>
              <ol className="stepper">{method.envelopes.map((e, i) => (
                <li key={i}><span className="step-n">{i + 1}</span><div><strong>{e?.name || `Envelope ${i + 1}`}</strong>{e?.gate && <Chip tone="neutral">{e.gate}</Chip>}<p className="small muted">{e?.contents}</p></div></li>
              ))}</ol>
            </>
          )}
          {Array.isArray(method.stages) && method.stages.length > 0 && (
            <>
              <h4 className="sub-head">Stages</h4>
              <ol className="stepper">{method.stages.map((s, i) => <li key={i}><span className="step-n">{i + 1}</span><div><strong>{s?.name}</strong>{s?.timing && <span className="small muted"> · {s.timing}</span>}</div></li>)}</ol>
            </>
          )}
          {method.summary_rule && <><h4 className="sub-head">Rule as stated</h4><p className="small">{method.summary_rule}</p></>}
          {method.cleared_by_validation && <p className="small muted">Set aside by validation (not used for a {method.type} tender): <Value v={method.cleared_by_validation} /></p>}
        </Panel>
      </div>

      <div className="two-col">
        <Panel title="Documents analysed">
          <ul className="doc-list">
            {view.documents.base.map((f) => <li key={f}><span className="doc-badge role-rfp">RFP</span><span>{f}</span><Chip tone="neutral">{ROLE_LABELS.rfp}</Chip></li>)}
            {am.docs.map((d) => <li key={d.n}><span className={`doc-badge role-${d.role}`}>A{d.n}</span><span title={d.file}>{shortFile(d.file || 'Unattributed')}</span><Chip tone="neutral">{d.roleLabel}</Chip>
              <span className="small muted">{d.changes.length} {d.changes.length === 1 ? 'change' : 'changes'}</span></li>)}
          </ul>
        </Panel>
        <Panel title="Verification">
          <p className="small muted">Each item is checked by code against the tender's own text. Verified means the value was found there; review means a person should look.</p>
          <ConfidenceBars conf={review.sectionConf} />
        </Panel>
      </div>

      {o.otherMeta.length > 0 && (
        <Panel title="Other tender details">
          <dl className="kv">{o.otherMeta.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        </Panel>
      )}
      {o.lots.length > 0 && (
        <Panel title="Lots" count={o.lots.length}><Value v={o.lots} /></Panel>
      )}
    </div>
  )
}
