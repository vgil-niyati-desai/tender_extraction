import { useEffect, useState } from 'react'
import { downloadCsv, eligibilityCsv, technicalCsv, amendmentsCsv } from '../lib/csv.js'
import { fmtNum, humanize } from '../lib/format.js'
import { href } from '../lib/router.js'
import { Card, Chip, Disclosure, Icon, Lead, useAnalysis } from '../components/ui.jsx'

const API = '/api'

function DownloadRow({ icon, title, detail, children }) {
  return (
    <li className="dl-row">
      <span className="dl-icon"><Icon name={icon} size={18} /></span>
      <div className="dl-body">
        <strong>{title}</strong>
        <span className="dl-detail">{detail}</span>
      </div>
      <div className="dl-actions">{children}</div>
    </li>
  )
}

/** Downloads and exports. `embedded` = shown at the end of the Documents tab. */
export default function Reports({ embedded = false }) {
  const { view, jobId, job } = useAnalysis()
  const [preview, setPreview] = useState(false)
  const [metrics, setMetrics] = useState(null)

  useEffect(() => {
    if (!jobId) return
    fetch(`${API}/jobs/${jobId}/metrics`).then((r) => (r.ok ? r.json() : null)).then(setMetrics).catch(() => setMetrics(null))
  }, [jobId])

  const ready = Boolean(job?.report_available)
  const ex = view.extraction || {}
  const calls = Array.isArray(ex.calls) ? ex.calls : []
  const slug = (view.meta.reference_no || view.title || 'tender').replace(/[^A-Za-z0-9]+/g, '-').slice(0, 40)

  return (
    <div className="section">
      {embedded ? (
        <div className="section-heading">
          <h2>Reports &amp; downloads</h2>
          <p>Take this analysis out of the app: the PDF report, spreadsheets for the bid team, or a print view.</p>
        </div>
      ) : <Lead>Take this analysis out of the app: the PDF report, spreadsheets for the bid team, or a print view.</Lead>}

      {!ready && (
        <p className="dl-held">Downloads become available once the analysis has finished.</p>
      )}

      <div className="card">
        <ul className="dl-list">
          <DownloadRow icon="doc" title="Tender analysis report (PDF)" detail="Summary, eligibility table, technical score sheet, amendments before and after, and points to check.">
            <button type="button" className="btn small ghost" disabled={!ready} onClick={() => setPreview(!preview)}>
              {preview ? 'Hide preview' : 'Preview'}
            </button>
            <a className={`btn small primary ${ready ? '' : 'disabled'}`} href={ready ? `${API}/jobs/${jobId}/report.pdf` : undefined} aria-disabled={!ready}>
              <Icon name="download" size={14} />Download PDF
            </a>
          </DownloadRow>
          <DownloadRow icon="list" title="Spreadsheets (CSV)" detail="Eligibility, technical scoring and amendments, ready for Excel.">
            <button type="button" className="btn small" disabled={!ready} onClick={() => downloadCsv(`${slug}-eligibility.csv`, eligibilityCsv(view))}>Eligibility</button>
            <button type="button" className="btn small" disabled={!ready || !view.technical.rows} onClick={() => downloadCsv(`${slug}-technical.csv`, technicalCsv(view))}>Technical</button>
            <button type="button" className="btn small" disabled={!ready || !view.amendments.changes.length} onClick={() => downloadCsv(`${slug}-amendments.csv`, amendmentsCsv(view))}>Amendments</button>
          </DownloadRow>
          <DownloadRow icon="printer" title="Print view" detail="Every section on one page with all rows expanded, for printing or saving as PDF.">
            <a className="btn small" href={href(['jobs', jobId, 'print'])} target="_blank" rel="noreferrer">
              <Icon name="external" size={14} />Open print view
            </a>
          </DownloadRow>
          <DownloadRow icon="file" title="Structured data (JSON)" detail="The full extraction with page citations, for other tools.">
            <a className={`btn small ${ready ? '' : 'disabled'}`} href={ready ? `${API}/jobs/${jobId}/rubric.json` : undefined} aria-disabled={!ready}>
              <Icon name="download" size={14} />Download JSON
            </a>
          </DownloadRow>
        </ul>
      </div>

      {preview && ready && <iframe className="pdf-preview" title="Tender analysis report" src={`${API}/jobs/${jobId}/report.pdf#view=FitH`} />}

      <Card title="Technical notes" sub="Extraction diagnostics, model metadata, file roles, and internal IDs">
        <Disclosure summary="Show extraction & pipeline technical details">
          <dl className="kv">
            <div><dt>Extraction model</dt><dd>{ex.model || '—'}{ex.second_model ? ` · second opinion ${ex.second_model}` : ''}</dd></div>
            <div><dt>OCR page readers</dt><dd>{Array.isArray(ex.ocr_models) ? ex.ocr_models.join(', ') : '—'}</dd></div>
            <div><dt>Context mode</dt><dd>{ex.context_mode ? humanize(ex.context_mode) : '—'}{ex.rfp_pages ? ` · ${ex.rfp_pages_sent ?? '?'} of ${ex.rfp_pages} RFP pages` : ''}</dd></div>
            <div><dt>Pipeline mode</dt><dd>{ex.mode || '—'}{ex.call_ceiling ? ` · ceiling ${ex.call_ceiling} calls` : ''}</dd></div>
            <div><dt>Model calls</dt><dd className="num">{calls.length}</dd></div>
            {Array.isArray(ex.pages_read_from_image) && (
              <div>
                <dt>Pages read from image</dt>
                <dd>{ex.pages_read_from_image.length ? ex.pages_read_from_image.map((p) => (typeof p === 'object' ? `${p.file || ''} p.${p.page}` : String(p))).join(', ') : 'None (all pages had digital text)'}</dd>
              </div>
            )}
            {metrics?.total_seconds && <div><dt>Processing time</dt><dd className="num">{fmtNum(metrics.total_seconds)} s</dd></div>}
            {job?.imported && <div><dt>Source record</dt><dd><Chip tone="muted">Imported rubric</Chip> <span className="mono small">{job.label}</span></dd></div>}
            <div><dt>Verification summary</dt><dd className="num">{view.review.total.verified} verified · {view.review.total.review} flagged for review</dd></div>
          </dl>

          {Array.isArray(ex.files) && ex.files.length > 0 && (
            <>
              <h4 className="sub-head">Files and classification</h4>
              <div className="table-wrap">
                <table className="grid small">
                  <thead><tr><th>File</th><th>Role</th><th>Classified by</th></tr></thead>
                  <tbody>
                    {ex.files.map((f, i) => (
                      <tr key={i}>
                        <td>{f.name}</td>
                        <td>{humanize(ex.file_roles?.[f.name] || f.role || '')}</td>
                        <td className="muted">{f.classified_by || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {calls.length > 0 && (
            <Disclosure summary={`Model call log (${calls.length})`}>
              <div className="table-wrap">
                <table className="grid small">
                  <thead><tr><th>Section</th><th>Purpose</th><th>Model</th><th>Finish</th><th>Outcome</th><th className="r">Tokens in / out</th></tr></thead>
                  <tbody>
                    {calls.map((c, i) => (
                      <tr key={i}>
                        <td>{c.section || '—'}</td>
                        <td>{c.purpose}</td>
                        <td>{c.model || ex.model}</td>
                        <td>{c.finish_reason || '—'}</td>
                        <td>{c.outcome || '—'}</td>
                        <td className="r num">{c.usage ? `${c.usage.prompt_tokens ?? '?'} / ${c.usage.completion_tokens ?? '?'}` : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Disclosure>
          )}

          {Array.isArray(ex.document_errors) && ex.document_errors.length > 0 && (
            <p className="banner warn"><Icon name="alert" size={14} /><span>Document errors: {ex.document_errors.map((e) => (typeof e === 'object' ? JSON.stringify(e) : e)).join('; ')}</span></p>
          )}
        </Disclosure>
      </Card>
    </div>
  )
}
