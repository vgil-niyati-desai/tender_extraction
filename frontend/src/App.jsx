import { useEffect, useState } from 'react'
import './App.css'
import LegacyReports from './LegacyReports.jsx'

const API = '/api'
const TERMINAL = ['complete', 'incomplete', 'failed']

const STAGES = {
  queued: 'Queued',
  classifying: 'Sorting RFP and amendment files',
  reading_pages: 'Reading pages (typed text first, image pages with two readers)',
  extracting_rubric: 'Extracting the evaluation rubric',
  validating: 'Checking every row against the tender pages',
  writing_report: 'Writing the report',
  complete: 'Complete',
  incomplete: 'Incomplete',
  failed: 'Failed',
}

function text(value) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function FileField({ id, label, hint, accept, files, onChange }) {
  return (
    <div className="file-field">
      <label htmlFor={id}><strong>{label}</strong><small>{hint}</small></label>
      <input id={id} type="file" multiple accept={accept} onChange={(e) => onChange([...(e.target.files || [])])} />
      {files.length > 0 && <ul className="file-list">{files.map((f) => <li key={f.name}>{f.name}</li>)}</ul>}
    </div>
  )
}

function ConfidenceBadge({ conf }) {
  if (!conf) return null
  return conf.status === 'verified'
    ? <span className="badge ok">verified</span>
    : <span className="badge review" title={(conf.reasons || []).join(', ')}>review</span>
}

function evidenceLabel(row) {
  const labels = {
    found_on_cited_page: 'Found word for word',
    found: 'Found word for word',
    found_on_other_page: 'Found; page corrected',
    not_found_in_source: 'Not found: review',
  }
  let label = labels[row.evidence_status] || row.evidence_status || ''
  if (row.verification_status === 'visual_source_verification_required') label += ' (image page)'
  return label
}

function PageRef({ row }) {
  return (
    <span>
      {text(row.rfp_page)}
      {row.page_cited_by_model && <small className="muted"> (model said {row.page_cited_by_model})</small>}
    </span>
  )
}

function Slabs({ slabs }) {
  if (!slabs?.length) return '—'
  return (
    <ul className="plain-list">
      {slabs.map((s, i) => <li key={i}>{text(s.label)}: <strong>{text(s.marks)}</strong></li>)}
    </ul>
  )
}

function RubricView({ rubric }) {
  const meta = rubric.tender_meta || {}
  const method = rubric.evaluation_method || {}
  const validation = rubric.validation || {}
  const warnings = validation.warnings || []
  const keyDates = validation.key_dates || {}
  const tqTotal = (rubric.tq_criteria || []).reduce((sum, row) => sum + Number(row.max_marks || 0), 0)
  return (
    <div className="rubric-view">
      <section>
        <h3>Tender details</h3>
        <table className="kv"><tbody>
          {[
            ['Title', meta.title], ['Authority', meta.authority], ['Reference', meta.reference_no],
            ['Original submission date', meta.original_submission_date], ['Final submission date', meta.final_submission_date],
            ['Final bid opening', meta.final_bid_open_date], ['Tender fee', meta.tender_fee],
            ['Processing fee', meta.tender_processing_fee], ['EMD', meta.emd_amount], ['Bid validity (days)', meta.bid_validity_days],
            ['Method', method.type], ['Minimum technical score', method.min_technical_score],
            ['Total technical marks', method.total_technical_marks],
            ['Weights (tech / commercial)', method.technical_weight === null || method.technical_weight === undefined
              ? 'Not applicable' : `${method.technical_weight} / ${method.commercial_weight}`],
            ['Commercial formula', method.commercial_formula || 'Not applicable'],
          ].map(([k, v]) => <tr key={k}><th>{k}</th><td>{text(v)}</td></tr>)}
        </tbody></table>
        {method.cleared_by_validation && (
          <p className="note">Cleared by validation (not used by a {method.type} tender): {text(method.cleared_by_validation)}</p>
        )}
      </section>

      <section>
        <h3>Eligibility criteria ({(rubric.pq_criteria || []).length})</h3>
        <div className="table-wrap"><table className="grid">
          <thead><tr><th>ID</th><th>Sl</th><th>Stage / category</th><th>Requirement</th><th>Evidence required</th><th>Page</th><th>Source check</th></tr></thead>
          <tbody>
            {(rubric.pq_criteria || []).map((row) => (
              <tr key={row.id} className={row.needs_review ? 'needs-review' : ''}>
                <td>{row.id}</td><td>{text(row.rfp_sl_no)}</td>
                <td>{text(row.stage)}{row.category ? ` / ${row.category}` : ''}
                  {row.applies_to_bidder_type?.length && row.applies_to_bidder_type[0] !== 'all' && <small className="muted"><br />{row.applies_to_bidder_type.join(', ')}</small>}</td>
                <td>{text(row.requirement)}</td>
                <td>{text(row.evidence_required)}</td><td><PageRef row={row} /></td><td>{evidenceLabel(row)} <ConfidenceBadge conf={row.confidence} /></td>
              </tr>
            ))}
          </tbody>
        </table></div>
      </section>

      <section>
        <h3>Technical score sheet ({tqTotal} of {text(method.total_technical_marks)} marks)</h3>
        <div className="table-wrap"><table className="grid">
          <thead><tr><th>ID</th><th>Sl</th><th>Criterion, marking and CV sub-marks</th><th>Max</th><th>Slabs</th><th>Mode</th><th>Page</th><th>Source check</th></tr></thead>
          <tbody>
            {(rubric.tq_criteria || []).map((row) => (
              <tr key={row.id} className={row.needs_review ? 'needs-review' : ''}>
                <td>{row.id}</td><td>{text(row.rfp_sl_no)}</td>
                <td><strong>{text(row.title)}</strong><br />{text(row.description)}</td>
                <td>{text(row.max_marks)}</td><td><Slabs slabs={row.slabs} /></td><td>{text(row.evaluation_mode)}</td>
                <td><PageRef row={row} /></td><td>{evidenceLabel(row)} <ConfidenceBadge conf={row.confidence} /></td>
              </tr>
            ))}
          </tbody>
        </table></div>
      </section>

      {(() => {
        const em = rubric.evaluation_method || {}
        const tm = rubric.tender_meta || {}
        const items = [['Lots', tm.lots], ['Envelopes', em.envelopes], ['L1 basis', em.l1_basis],
          ['Price preferences', em.price_preferences], ['JV rules', em.jv_rules], ['Bid security', tm.bid_security],
          ['Contract terms', rubric.contract_terms]].filter(([, v]) => v && (typeof v !== 'object' || Object.keys(v).length))
        return items.length > 0 && (
          <section>
            <h3>Lots, envelopes, preferences and contract terms</h3>
            <table className="kv"><tbody>{items.map(([k, v]) => <tr key={k}><th>{k}</th><td>{text(v)}</td></tr>)}</tbody></table>
          </section>
        )
      })()}

      <section>
        <h3>Amendments</h3>
        {(rubric.corrigenda_changes || []).length === 0 ? <p className="muted">No changes recorded.</p> : (
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>Amendment</th><th>Clause</th><th>Before</th><th>After</th><th>Impact</th></tr></thead>
            <tbody>
              {rubric.corrigenda_changes.map((c, i) => (
                <tr key={i}><td>{text(c.source_file)}</td><td>{text(c.clause_ref)}</td><td>{text(c.before)}</td><td>{text(c.after)}</td><td>{text(c.impact)}</td></tr>
              ))}
            </tbody>
          </table></div>
        )}
        {['submission', 'opening'].map((kind) => (keyDates[kind] || []).length > 0 && (
          <p className="note" key={kind}>
            {kind === 'submission' ? 'Submission deadline' : 'Bid opening'} as printed in each document:{' '}
            {keyDates[kind].map((d) => `${d.date} (${d.source})`).join(' → ')}
          </p>
        ))}
      </section>

      <section>
        <h3>Ambiguities ({(rubric.ambiguities || []).length})</h3>
        {(rubric.ambiguities || []).length === 0 ? <p className="muted">None recorded.</p> : (
          <ul className="plain-list">
            {rubric.ambiguities.map((a, i) => (
              <li key={i}>
                <strong>{text(a.page)}</strong>: “{text(a.quote)}” — {text(a.issue)}
                <small className="muted"> ({a.origin === 'validation' ? 'found by validation' : a.confirmed_by_validation ? 'model, confirmed by validation' : 'model'})</small>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h3>Needs review ({(rubric.confidence_summary?.review_items || []).length})</h3>
        <p className="note">
          {rubric.confidence_summary?.total?.verified ?? 0} items verified from the tender's own text;
          {' '}{rubric.confidence_summary?.total?.review ?? 0} need a person to check.
        </p>
        {(rubric.confidence_summary?.review_items || []).length === 0 ? <p className="muted">Nothing needs review.</p> : (
          <div className="table-wrap"><table className="grid">
            <thead><tr><th>Section</th><th>Item</th><th>Why</th><th>Page</th></tr></thead>
            <tbody>
              {rubric.confidence_summary.review_items.map((i, k) => (
                <tr key={k} className="needs-review"><td>{i.section}</td><td>{text(i.item)}</td>
                  <td>{(i.reasons || []).join(', ')}
                    {Object.entries(i.values || {}).map(([who, v]) => <div key={who} className="muted">{who}: {text(v)}</div>)}
                  </td><td>{text(i.page)}</td></tr>
              ))}
            </tbody>
          </table></div>
        )}
      </section>

      <section>
        <h3>Validation warnings ({warnings.length})</h3>
        {warnings.length === 0 ? <p className="muted">No warnings.</p> : (
          <ul className="plain-list warnings">
            {warnings.map((w, i) => (
              <li key={i} className={w.severity === 'blocking' ? 'blocking' : ''}>
                <code>{w.check}</code> {w.message}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}

function App() {
  const [config, setConfig] = useState(null)
  const [legacy, setLegacy] = useState(false)
  const [rfpFiles, setRfpFiles] = useState([])
  const [amendmentFiles, setAmendmentFiles] = useState([])
  const [otherFiles, setOtherFiles] = useState([])
  const [job, setJob] = useState(null)
  const [rubric, setRubric] = useState(null)
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState(false)
  const [pollKey, setPollKey] = useState(0)

  useEffect(() => {
    fetch(`${API}/config`).then((r) => r.json()).then(setConfig).catch(() => setConfig(null))
  }, [])

  useEffect(() => {
    if (!job?.job_id) return undefined
    let active = true
    let timer
    const poll = async () => {
      try {
        const response = await fetch(`${API}/jobs/${job.job_id}`)
        const body = await response.json()
        if (!response.ok) throw new Error(body.detail || 'Could not read the job.')
        if (!active) return
        setJob(body)
        if (TERMINAL.includes(body.status)) {
          const view = await fetch(`${API}/jobs/${job.job_id}/rubric`)
          if (view.ok && active) setRubric((await view.json()).rubric)
          return
        }
        timer = window.setTimeout(poll, 2000)
      } catch (pollError) {
        if (active) {
          setError(pollError.message || 'Lost contact with the local service.')
          timer = window.setTimeout(poll, 4000)
        }
      }
    }
    timer = window.setTimeout(poll, 800)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [job?.job_id, pollKey])

  const submit = async (event) => {
    event.preventDefault()
    if (!rfpFiles.length && !otherFiles.length) {
      setError('Choose the base RFP PDF.')
      return
    }
    setError('')
    setRubric(null)
    setUploading(true)
    const form = new FormData()
    rfpFiles.forEach((f) => form.append('rfp_files', f))
    amendmentFiles.forEach((f) => form.append('amendment_files', f))
    otherFiles.forEach((f) => form.append('files', f))
    try {
      const response = await fetch(`${API}/jobs`, { method: 'POST', body: form })
      const body = await response.json()
      if (!response.ok) {
        const detail = typeof body.detail === 'string' ? body.detail : body.detail?.message
        throw new Error(detail || 'The upload failed.')
      }
      setJob(body)
    } catch (uploadError) {
      setError(uploadError.message || 'The upload failed.')
    } finally {
      setUploading(false)
    }
  }

  const reset = () => {
    setJob(null)
    setRubric(null)
    setError('')
    setRfpFiles([])
    setAmendmentFiles([])
    setOtherFiles([])
  }

  if (legacy) return <LegacyReports onBack={() => setLegacy(false)} />

  const terminal = job && TERMINAL.includes(job.status)
  return (
    <main className="app-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Tender rubric home">
          <span className="brand-mark">TR</span>
          <span>Tender Rubric Extraction</span>
        </a>
        {config?.legacy_reports_enabled && (
          <button type="button" className="text-button" onClick={() => setLegacy(true)}>Legacy reports</button>
        )}
      </header>

      <section className="intro compact">
        <h1>Evaluation rubric from a tender</h1>
        <p className="intro-copy">
          Upload the RFP and its amendments. The eligibility and technical criteria are extracted and every row is checked
          word for word against the tender pages. Rows that cannot be found are flagged for review.
        </p>
      </section>

      <section className="workspace">
        {!job && (
          <form className="upload-card" onSubmit={submit}>
            <FileField id="rfp" label="Base RFP (PDF or Word)" hint="One or more PDF / Word files" accept="application/pdf,.pdf,.docx,.doc,.odt,.rtf"
              files={rfpFiles} onChange={setRfpFiles} />
            <FileField id="amendments" label="Amendments" hint="Corrigenda, addenda, pre-bid replies, extension notices · PDF, HTML or TXT"
              accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={amendmentFiles} onChange={setAmendmentFiles} />
            <FileField id="other" label="Unsorted files (optional)" hint="Sorted automatically by file name and first page"
              accept=".pdf,.html,.htm,.txt,.docx,.doc,.odt,.rtf" files={otherFiles} onChange={setOtherFiles} />
            <div className="upload-footer">
              <p>Files are processed on this machine and on the private LLMThing server only.</p>
              <button className="primary-button" type="submit" disabled={uploading}>
                {uploading ? 'Uploading…' : 'Extract rubric'}
              </button>
            </div>
            {error && <p className="error-banner" role="alert">{error}</p>}
          </form>
        )}

        {job && (
          <section className="job-card" aria-live="polite">
            <div className="card-heading">
              <div>
                <p className="eyebrow">Job {job.job_id.slice(0, 8)}</p>
                <h2>{job.files.filter((f) => f.role === 'rfp' || f.label === 'rfp').map((f) => f.name).join(', ') || 'Tender'}</h2>
              </div>
              <span className={`status-pill status-${job.status}`}>{STAGES[job.stage] || job.stage}</span>
            </div>

            <p className="muted">
              Pages read {job.pages_done} / {job.pages_total} · from the image {job.pages_image_read}
              {job.pages_failed > 0 && ` · unreadable ${job.pages_failed}`} · extraction calls {job.extraction_calls}
              {job.context_mode && ` · RFP sent as ${job.context_mode === 'full_text' ? 'full text' : 'key pages'}`}
            </p>
            {!terminal && <div className="progress-track"><span className="progress-indicator" /></div>}

            <ul className="plain-list file-roles">
              {job.files.map((f) => (
                <li key={f.name}>
                  {f.name}: <strong>{f.role || f.label}</strong>
                  {f.classified_by && <small className="muted"> ({f.classified_by})</small>}
                  {f.duplicate_of && <small className="muted"> — duplicate of {f.duplicate_of}, not used</small>}
                </li>
              ))}
            </ul>

            {job.status === 'failed' && <p className="error-banner" role="alert">{job.error || job.error_code}</p>}
            {job.status === 'incomplete' && (
              <p className="error-banner" role="alert">
                INCOMPLETE: {job.completeness_problem}. Downloads are blocked until this is resolved.
              </p>
            )}
            {job.issues?.length > 0 && (
              <ul className="plain-list warnings">{job.issues.map((issue) => <li key={issue}>{issue}</li>)}</ul>
            )}

            {job.report_available && (
              <div className="download-section">
                <a className="download-card" href={`${API}/jobs/${job.job_id}/report.pdf`}>
                  <span><strong>Rubric report</strong><small>PDF</small></span>
                </a>
                <a className="download-card" href={`${API}/jobs/${job.job_id}/rubric.json`}>
                  <span><strong>rubric.json</strong><small>Structured data with validation</small></span>
                </a>
              </div>
            )}

            {rubric && <RubricView rubric={rubric} />}

            <div className="job-footer">
              {terminal && job.status !== 'complete' && (
                <button type="button" className="text-button" onClick={async () => {
                  const r = await fetch(`${API}/jobs/${job.job_id}/resume`, { method: 'POST' })
                  if (r.ok) { setRubric(null); setJob(await r.json()); setPollKey((k) => k + 1) }
                }}>Run again</button>
              )}
              <button type="button" className="text-button" onClick={reset}>New tender</button>
            </div>
          </section>
        )}
      </section>
    </main>
  )
}

export default App
