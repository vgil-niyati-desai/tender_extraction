import { countdown, fmtNum, humanize, num } from '../lib/format.js'
import { stageBadge } from '../lib/desk.js'
import { AmendedChip, Card, CheckFlag, Chip, Icon, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

function FactTile({ label, icon, value, sub, warning, amendedSubject, confidence, children }) {
  return (
    <div className="fact-tile">
      <span className="fact-label">{icon && <Icon name={icon} size={13} />}{label}</span>
      <div className="fact-val">{children || (value ? <span>{value}</span> : <span className="muted">Not stated</span>)}</div>
      {sub && <div className="fact-sub">{sub}</div>}
      {(warning || amendedSubject || confidence?.status === 'review') && (
        <div className="fact-flags">
          {amendedSubject && <AmendedChip subject={amendedSubject} />}
          {warning && <Chip tone="warn" icon="alert" title={warning}>Verify date</Chip>}
          {confidence?.status === 'review' && <CheckFlag confidence={confidence} inline />}
        </div>
      )}
    </div>
  )
}

export default function Overview() {
  const { view, desk, readiness, sectionHref, openSource, printAll } = useAnalysis()
  const { overview: o, method, technical, amendments: am, review } = view
  const byKey = (list, key) => list.find((f) => f.key === key)
  const deadline = byKey(view.dates, 'final_submission_date')
  const opening = byKey(view.dates, 'final_bid_open_date')
  const emd = byKey(view.fees, 'emd_amount')
  const tenderFee = byKey(view.fees, 'tender_fee')
  const estVal = byKey(o.profile, 'estimated_value')
  const duration = byKey(o.profile, 'contract_duration') || byKey(o.profile, 'construction_period')
  const loc = byKey(o.profile, 'work_location') || byKey(o.profile, 'location')
  const tw = num(method.technical_weight)
  const fw = num(method.commercial_weight)
  const cd = deadline?.value ? countdown(deadline.value) : null
  const badge = stageBadge(desk)

  return (
    <div className="section">
      <Lead>The tender at a glance: scope, current deadlines and fees, how bids are evaluated, and the documents analysed.</Lead>

      <div className="hero-card">
        <h2 className="hero-title">{view.title}</h2>
        <div className="hero-meta">
          {o.authority && <span>{o.authority}</span>}
          {o.reference && <span className="mono">Ref. {o.reference}</span>}
          {o.location && <span>{o.location}</span>}
        </div>
        <div className="hero-chips">
          {o.methodLine && <Chip tone="info">{o.methodLine}</Chip>}
          {am.docs.length > 0 && (
            <a href={sectionHref('amendments')} style={{ textDecoration: 'none' }}>
              <Chip tone="amend" icon="history">{am.changes.length} amendment {am.changes.length === 1 ? 'change' : 'changes'} across {am.docs.length} {am.docs.length === 1 ? 'doc' : 'docs'}</Chip>
            </a>
          )}
          {review.count > 0 && (
            <a href={sectionHref('review')} style={{ textDecoration: 'none' }}>
              <Chip tone="warn" icon="flag">{review.count} {review.count === 1 ? 'item' : 'items'} to check</Chip>
            </a>
          )}
          {cd && <Chip tone={cd.tone} icon="clock">{cd.text}</Chip>}
        </div>
      </div>

      {!printAll && readiness && (
        <div className="readiness-bar">
          <div className="readiness-stats">
            <Chip tone={badge.tone}>{badge.label}</Chip>
            <span className="small">
              <strong>Eligibility:</strong>{' '}
              <span className="num">{readiness.eligibility.meets}</span> meets
              {readiness.eligibility.notMet > 0 && <>, <span className="tone-text-bad strong num">{readiness.eligibility.notMet}</span> doesn&apos;t meet</>}
              {readiness.eligibility.needDoc > 0 && <>, <span className="tone-text-warn strong num">{readiness.eligibility.needDoc}</span> need doc</>}
              {' '}· <span className="muted num">{readiness.eligibility.unchecked} unchecked</span>
            </span>
            {technical.rows > 0 && (
              <span className="small">
                <strong>Self-score:</strong>{' '}
                {readiness.technical.scoredCount > 0
                  ? <span className="num strong">{fmtNum(readiness.technical.selfScore)}{readiness.technical.statedTotal ? ` / ${fmtNum(readiness.technical.statedTotal)}` : ''}</span>
                  : <span className="muted">Not scored yet</span>}
                {readiness.technical.minTech !== null && <span className="muted"> (min {fmtNum(readiness.technical.minTech)})</span>}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <a className="btn small" href={sectionHref('eligibility')}>Check eligibility</a>
            <a className="btn small primary" href={sectionHref('decision')}>Bid / No-bid decision</a>
          </div>
        </div>
      )}

      {view.extractionWarning && (
        <div className="banner warn"><Icon name="alert" size={15} /><span>{view.extractionWarning}</span></div>
      )}

      <div className="facts-grid">
        <FactTile
          label="Submission deadline"
          icon="clock"
          amendedSubject={deadline?.subject}
          confidence={deadline?.confidence}
          sub={deadline?.amended ? <>Original: <span className="struck">{deadline.original}</span></> : cd?.text}
        >
          {deadline?.value ? <span className="num">{deadline.value}</span> : null}
        </FactTile>

        <FactTile
          label="Bid opening"
          icon="calendar"
          amendedSubject={opening?.subject}
          warning={opening?.warning}
          confidence={opening?.confidence}
          sub={opening?.amended ? <>Original: <span className="struck">{opening.original}</span></> : null}
        >
          {opening?.value ? <span className="num">{opening.value}</span>
            : opening?.display ? <span className="small tone-text-warn">{opening.display}</span>
              : opening?.original ? <span className="num">{opening.original}</span> : null}
        </FactTile>

        <FactTile
          label="Estimated value"
          icon="wallet"
          value={estVal ? String(estVal.value) : null}
          sub={estVal?.hint ? `≈ ${estVal.hint}` : null}
          amendedSubject={estVal?.subject}
          confidence={estVal?.confidence}
        />

        <FactTile
          label="EMD (bid security)"
          icon="shield"
          value={emd ? String(emd.value) : null}
          sub={emd?.hint ? `≈ ${emd.hint}` : null}
          amendedSubject={emd?.subject}
          confidence={emd?.confidence}
        />

        <FactTile
          label="Tender fee"
          icon="wallet"
          value={tenderFee ? String(tenderFee.value) : null}
          sub={tenderFee?.hint ? `≈ ${tenderFee.hint}` : null}
          amendedSubject={tenderFee?.subject}
          confidence={tenderFee?.confidence}
        />

        <FactTile
          label="Evaluation method"
          icon="scale"
          value={o.methodLine || method.type || null}
          sub={method.min_technical_score != null ? `Min technical score: ${fmtNum(method.min_technical_score)}${method.total_technical_marks ? ` / ${fmtNum(method.total_technical_marks)}` : ''}` : null}
        />

        <FactTile
          label="Contract duration"
          icon="clock"
          value={duration ? String(duration.display || duration.value) : null}
          amendedSubject={duration?.subject}
        />

        <FactTile
          label="Location"
          icon="home"
          value={loc ? String(loc.display || loc.value) : null}
        />
      </div>

      <div className="two-col">
        <Card title="About this tender">
          {o.summary ? <p>{o.summary}</p> : <p className="muted">No summary was extracted.</p>}
          {o.scope && o.scope !== o.summary && (
            <>
              <h4 className="sub-head">Scope of work</h4>
              <p>{o.scope}</p>
            </>
          )}
          {o.keywords.length > 0 && (
            <div className="inline-list">{o.keywords.map((k) => <span key={k} className="tag">{k}</span>)}</div>
          )}
          {o.profile.filter((f) => !['reference_no', 'authority', 'estimated_value', 'contract_duration', 'construction_period', 'location', 'work_location'].includes(f.key)).length > 0 && (
            <dl className="kv">
              {o.profile.filter((f) => !['reference_no', 'authority', 'estimated_value', 'contract_duration', 'construction_period', 'location', 'work_location'].includes(f.key)).map((f) => (
                <div key={f.key}>
                  <dt>{f.label}</dt>
                  <dd>
                    <span>{f.display || (typeof f.value === 'object' ? <Value v={f.value} /> : String(f.value))}</span>
                    {f.hint && <span className="hint"> ≈ {f.hint}</span>}
                    {' '}<SourceChips refs={f.sources} />
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </Card>

        <Card title="How bids are evaluated">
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
                  <div className="weight-bar">
                    <span className="w-tech" style={{ width: `${tw * 100}%` }}>Technical {Math.round(tw * 100)}%</span>
                    <span className="w-fin" style={{ width: `${fw * 100}%` }}>Financial {Math.round(fw * 100)}%</span>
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
            <>
              <h4 className="sub-head">Envelopes</h4>
              <ol className="stepper">
                {method.envelopes.map((e, i) => (
                  <li key={i}>
                    <span className="step-n">{i + 1}</span>
                    <div>
                      <strong>{e?.name || `Envelope ${i + 1}`}</strong>
                      {e?.gate && <> <Chip tone="muted">{e.gate}</Chip></>}
                      {e?.contents && <p className="small muted">{e.contents}</p>}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          )}
          {Array.isArray(method.stages) && method.stages.length > 0 && (
            <>
              <h4 className="sub-head">Evaluation stages</h4>
              <ol className="stepper">
                {method.stages.map((s, i) => (
                  <li key={i}>
                    <span className="step-n">{i + 1}</span>
                    <div><strong>{s?.name}</strong>{s?.timing && <span className="small muted"> · {s.timing}</span>}</div>
                  </li>
                ))}
              </ol>
            </>
          )}
          {method.summary_rule && (
            <>
              <h4 className="sub-head">Evaluation rule</h4>
              <p className="small">{method.summary_rule}</p>
            </>
          )}
        </Card>
      </div>

      <Card title="Document legend" count={view.docs.legend.length} sub="Short codes used in source links across every screen">
        {view.docs.legend.length === 0 ? (
          <p className="muted small">No source documents listed.</p>
        ) : (
          <ul className="doc-legend">
            {view.docs.legend.map((d) => {
              const amDoc = am.docs.find((x) => x.file === d.file)
              return (
                <li key={d.code + d.file}>
                  <button
                    type="button"
                    className={`doc-code role-${d.role}`}
                    style={{ cursor: 'pointer' }}
                    title={`Open ${d.file} page 1`}
                    onClick={() => openSource({ file: d.file, page: 1, label: d.file })}
                  >
                    {d.code}
                  </button>
                  <span className="strong" style={{ overflowWrap: 'anywhere' }}>{d.file}</span>
                  <Chip tone="muted">{d.label}</Chip>
                  {d.published && <span className="small muted">published {d.published}</span>}
                  {amDoc && <span className="small muted num">{amDoc.changes.length} {amDoc.changes.length === 1 ? 'change' : 'changes'}</span>}
                </li>
              )
            })}
          </ul>
        )}
      </Card>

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
