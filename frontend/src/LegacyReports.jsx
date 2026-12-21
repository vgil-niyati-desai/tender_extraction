import { useEffect, useRef, useState } from 'react'
import './App.css'
import './legacy.css'

// Legacy requirements/qualification flow (opt-in on the server: TENDER_LEGACY_REPORTS=true).
const API = '/api/legacy'

function formatStage(stage) {
  const labels = {
    queued: 'Queued for analysis',
    checking_llmthing_configuration: 'Checking analysis configuration',
    primary_reader_reading_pages: 'Reading tender pages',
    primary_reader_analyzing: 'Analyzing tender content',
    primary_reader_preparing_reports: 'Preparing report content',
    independent_reviewer_reading_pages: 'Independently reading tender pages',
    independent_reviewer_analyzing: 'Checking tender findings',
    independent_reviewer_reviewing_primary_findings: 'Independently reviewing findings and reports',
    reconciling_model_findings: 'Reconciling findings and review notes',
    reconciling_cross_tender_relationships: 'Validating source references and cross-references',
    generating_reports: 'Validating and generating reports',
    complete: 'Analysis complete',
    incomplete: 'Analysis incomplete',
    failed: 'Processing failed',
  }
  const value = stage || 'queued'
  if (labels[value]) return labels[value]
  return value
    .replace(/^(primary_reader|independent_reviewer)_/, '')
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function statusLabel(status) {
  if (status === 'complete') return 'Analysis complete'
  if (status === 'incomplete') return 'Analysis incomplete'
  if (status === 'failed') return 'Processing failed'
  return 'Analysis in progress'
}

function neutralizeUserText(text) {
  return String(text || '')
    .replace(/gemma-4-26b-a4b|gemma/gi, 'analysis process')
    .replace(/lightonocr-3-4b|lightonocr/gi, 'review process')
    .replace(/primary reader|primary model/gi, 'analysis process')
    .replace(/independent reviewer|reviewer model/gi, 'review process')
}

function reportWorkflowLabel(job, prepared, reviewed) {
  if (job.partial_reports?.length) return 'Partial PDFs available where generated'
  if (job.status === 'failed') return 'Processing failed'
  if (job.status === 'incomplete') return 'Analysis or review incomplete'
  if (job.reports_available && job.status === 'complete') return 'PDF generated and ready'
  if (job.stage === 'generating_reports') return 'Generating PDF'
  if (prepared && reviewed) return 'Review complete · preparing PDF'
  if (job.stage.includes('preparing_reports')) return 'Preparing report content'
  if (job.stage.includes('reviewing')) return 'Independent review in progress'
  if (job.stage.includes('reconcil')) return 'Reconciling findings and review notes'
  return 'Waiting for complete analysis and independent review'
}

function LegacyReports({ onBack }) {
  const [file, setFile] = useState(null)
  const [job, setJob] = useState(null)
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState(false)
  const inputRef = useRef(null)

  useEffect(() => {
    if (!job?.job_id || ['complete', 'incomplete', 'failed'].includes(job.status)) return undefined

    let active = true
    let timer
    const poll = async () => {
      try {
        const response = await fetch(`${API}/jobs/${job.job_id}`)
        const body = await response.json()
        if (!response.ok) throw new Error(body.detail || 'Could not read job status.')
        if (!active) return
        setJob(body)
        if (!['complete', 'incomplete', 'failed'].includes(body.status)) {
          timer = window.setTimeout(poll, 2000)
        }
      } catch (pollError) {
        if (active) {
          setError(neutralizeUserText(pollError.message || 'Lost contact with the local analysis service.'))
          timer = window.setTimeout(poll, 4000)
        }
      }
    }

    timer = window.setTimeout(poll, 1200)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [job?.job_id, job?.status])

  const chooseFile = (event) => {
    const selected = event.target.files?.[0] || null
    setFile(selected)
    setError('')
  }

  const submit = async (event) => {
    event.preventDefault()
    if (!file) {
      setError('Choose a tender PDF to begin.')
      return
    }
    setError('')
    setJob(null)
    setUploading(true)
    const form = new FormData()
    form.append('file', file)
    try {
      const response = await fetch(`${API}/jobs`, { method: 'POST', body: form })
      const body = await response.json()
      if (!response.ok) {
        const detail = typeof body.detail === 'string' ? body.detail : body.detail?.message
        throw new Error(detail || 'The PDF could not be uploaded.')
      }
      setJob(body)
    } catch (uploadError) {
      setError(neutralizeUserText(uploadError.message || 'The upload failed.'))
    } finally {
      setUploading(false)
    }
  }

  const reset = () => {
    setJob(null)
    setError('')
    setFile(null)
    if (inputRef.current) inputRef.current.value = ''
  }

  const coverage = job?.pages || []
  const counts = coverage.reduce((result, page) => {
    result[page.state] = (result[page.state] || 0) + 1
    return result
  }, {})
  const readCount = coverage.filter((page) => page.state !== 'pending').length
  const analyzedCount = coverage.filter((page) => page.analyzed).length
  const reviewedCount = coverage.filter((page) => page.independently_reviewed).length
  const terminal = job && ['complete', 'incomplete', 'failed'].includes(job.status)
  return (
    <main className="app-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Tender Analysis home">
          <span className="brand-mark">TA</span>
          <span>Tender Analysis</span>
        </a>
        <button type="button" className="text-button" onClick={onBack}>Back to rubric extraction</button>
      </header>

      <section className="intro">
        <p className="eyebrow">Legacy flow · requirements and qualification reports</p>
        <h1>Understand every requirement.<br /><span>Keep every source in reach.</span></h1>
        <p className="intro-copy">
          Upload a tender PDF for page-by-page reading, requirements analysis and
          qualification review. Download two cited reports when processing finishes.
        </p>
      </section>

      <section className="workspace" aria-label="Tender analysis">
        {!job && (
          <form className="upload-card" onSubmit={submit}>
            <div className="card-heading">
              <div>
                <p className="eyebrow">New analysis</p>
                <h2>Upload tender document</h2>
              </div>
              <span className="step-count">01 / PDF</span>
            </div>
            <label className={`drop-zone ${file ? 'has-file' : ''}`} htmlFor="tender-file">
              <input
                ref={inputRef}
                id="tender-file"
                type="file"
                accept="application/pdf,.pdf"
                onChange={chooseFile}
              />
              <span className="upload-icon" aria-hidden="true">↑</span>
              <span className="drop-title">{file ? file.name : 'Choose a PDF to analyse'}</span>
              <span className="drop-hint">
                {file
                  ? `${(file.size / (1024 * 1024)).toFixed(1)} MB · Ready to upload`
                  : 'Select a file from your device · PDF only · Up to 50 MB'}
              </span>
              <span className="browse-button">Browse files</span>
            </label>
            <div className="upload-footer">
              <p>Documents are processed for this job and stored temporarily on this machine.</p>
              <button
                className="primary-button"
                type="submit"
                disabled={!file || uploading}
              >
                {uploading ? 'Uploading…' : 'Start tender analysis'}
                {!uploading && <span aria-hidden="true">→</span>}
              </button>
            </div>
            {error && <p className="error-banner" role="alert">{error}</p>}
          </form>
        )}

        {job && (
          <section className="job-card" aria-live="polite">
            <div className="card-heading">
              <div>
                <p className="eyebrow">Analysis job</p>
                <h2>{job.original_filename}</h2>
              </div>
              <span className={`status-pill status-${job.status}`}>{statusLabel(job.status)}</span>
            </div>

            {!terminal && (
              <div className="progress-block">
                <div className="progress-label">
                  <span>{formatStage(job.stage)}</span>
                  <span>{readCount} / {job.page_count} read · {analyzedCount} analyzed · {reviewedCount} independently reviewed</span>
                </div>
                <div className="progress-track"><span className="progress-indicator" /></div>
                {job.stage === 'primary_reader_analyzing' && (
                  <p className="muted-copy">
                    {job.primary_analysis_chunks_completed || 0} validated analysis chunks completed.
                    A page is counted after all its required content segments complete.
                  </p>
                )}
                <p className="muted-copy">
                  Tender pages are being read, reviewed, and reconciled. This can take several minutes.
                </p>
              </div>
            )}

            {terminal && (
              <div className={`terminal-message ${job.status === 'complete' ? 'success-message' : 'warning-message'}`}>
                <strong>{job.status === 'complete' ? 'Every page was read, analyzed and independently reviewed.' : 'Review the issues before relying on these reports.'}</strong>
                <span>
                  {job.status === 'failed'
                    ? 'Processing stopped. Available partial reports may be downloaded below.'
                    : `${counts.readable || 0} readable · ${counts.partially_readable || 0} partially readable · ${counts.unreadable || 0} unreadable · ${analyzedCount}/${job.page_count} analyzed · ${reviewedCount}/${job.page_count} independently reviewed`}
                </span>
              </div>
            )}

            <div className="coverage-section">
              <div className="section-title-row">
                <h3>Page coverage</h3>
                <span>{job.page_count} total</span>
              </div>

              <div className="coverage-section report-workflow">
                <div className="section-title-row">
                  <h3>PDF report generation</h3>
                  <span>{job.unresolved_disagreements || 0} unresolved</span>
                </div>
                <div className="model-run-list">
                  <div className="model-run-row">
                    <span>Requirements Report</span>
                    <strong>
                      {job.requirements_report_prepared ? 'Content prepared' : 'Content not ready'}
                    </strong>
                    <small>
                      {job.requirements_report_reviewed ? 'Independent review complete' : 'Independent review pending'}
                      {' · '}
                      {reportWorkflowLabel(
                        job,
                        job.requirements_report_prepared,
                        job.requirements_report_reviewed,
                      )}
                    </small>
                  </div>
                  <div className="model-run-row">
                    <span>Qualification Report</span>
                    <strong>
                      {job.qualification_report_prepared ? 'Content prepared' : 'Content not ready'}
                    </strong>
                    <small>
                      {job.qualification_report_reviewed ? 'Independent review complete' : 'Independent review pending'}
                      {' · '}
                      {reportWorkflowLabel(
                        job,
                        job.qualification_report_prepared,
                        job.qualification_report_reviewed,
                      )}
                    </small>
                  </div>
                </div>
                {terminal && job.status !== 'complete' && !job.reports_available && (
                  <p className="error-banner" role="status">
                    No validated report content is available. Review the processing notes below.
                  </p>
                )}
              </div>
              <div className="page-grid">
                {coverage.map((page) => (
                  <div
                    className={`page-chip page-${page.state}`}
                    key={page.page_number}
                    title={[
                      `Page reading: ${page.state}`,
                      `Analysis: ${page.primary_analyzed ? 'complete' : page.analyzed ? 'complete' : 'not confirmed'}`,
                      `Review: ${page.reviewer_analyzed ? 'complete' : 'not confirmed'}`,
                      `Findings check: ${page.reviewer_reviewed || page.independently_reviewed ? 'complete' : 'not confirmed'}`,
                      ...(page.issue_messages || []).map(neutralizeUserText),
                    ].join(' · ')}
                  >
                    {page.page_number}
                    {page.issue_count > 0 && <span aria-label={`${page.issue_count} issues`}>!</span>}
                  </div>
                ))}
              </div>
            </div>

            {job.issues?.length > 0 && (
              <div className="issues-section">
                <h3>Review notes</h3>
                <ul>
                  {job.issues.map((issue, index) => (
                    <li key={`${index}-${issue}`}>{neutralizeUserText(issue)}</li>
                  ))}
                </ul>
              </div>
            )}
            {coverage.some((page) => page.issue_messages?.length) && (
              <div className="issues-section page-issues">
                <h3>Page-specific issues</h3>
                <ul>
                  {coverage.flatMap((page) =>
                    (page.issue_messages || []).map((message, index) => (
                      <li key={`${page.page_number}-${index}`}>
                        <strong>Page {page.page_number}:</strong>                         {neutralizeUserText(message)}
                      </li>
                    )),
                  )}
                </ul>
              </div>
            )}

            {job.reports_available && (
              <div className="download-section">
                {(job.status === 'complete' || job.partial_reports?.includes('requirements')) &&
                <a className="download-card" href={`${API}/jobs/${job.job_id}/reports/requirements`}>
                  <span className="report-icon">R</span>
                  <span><strong>{job.status !== 'complete' ? 'PARTIAL ' : ''}Requirements Report</strong><small>PDF · bidder obligations and evidence</small></span>
                  <span className="download-arrow" aria-hidden="true">↓</span>
                </a>}
                {(job.status === 'complete' || job.partial_reports?.includes('qualification')) &&
                <a className="download-card" href={`${API}/jobs/${job.job_id}/reports/qualification`}>
                  <span className="report-icon">Q</span>
                  <span><strong>{job.status !== 'complete' ? 'PARTIAL ' : ''}Qualification Report</strong><small>PDF · tender criteria and thresholds</small></span>
                  <span className="download-arrow" aria-hidden="true">↓</span>
                </a>}
              </div>
            )}

            {job.error_code && <p className="error-banner" role="alert">{job.error_code}</p>}
            <div className="job-footer">
              <span>Job ID · {job.job_id}</span>
              <button type="button" className="text-button" onClick={reset}>Analyse another tender</button>
            </div>
          </section>
        )}
      </section>

      <footer className="page-footer">
        <span>Requirements and eligibility conditions are extracted from the tender only.</span>
        <span>Unclear or unreadable content is flagged, not silently omitted.</span>
      </footer>
    </main>
  )
}

export default LegacyReports
