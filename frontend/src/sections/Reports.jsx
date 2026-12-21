import { useEffect, useState } from 'react'
import { downloadCsv, eligibilityCsv, technicalCsv, amendmentsCsv } from '../lib/csv.js'
import { fmtNum, humanize } from '../lib/format.js'
import { href } from '../lib/router.js'
import { Chip, Disclosure, Icon, Panel, SectionHead, useAnalysis } from '../components/ui.jsx'

const API = '/api'

function ReportCard({ icon, title, detail, children }) {
  return (
    <div className="report-card">
      <span className="rc-icon"><Icon name={icon} size={20} /></span>
      <div className="rc-body"><strong>{title}</strong><p className="small muted">{detail}</p><div className="rc-actions">{children}</div></div>
    </div>
  )
}

export default function Reports() {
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
      <SectionHead icon="download" title="Reports & downloads"
        subtitle="The generated report, the structured data, spreadsheet exports, and how this analysis was produced." />
      {!ready && (
        <p className="notice"><Icon name="alert" size={14} />Downloads are blocked until the rubric is complete{view.completenessProblem ? `: ${view.completenessProblem}` : ''}. The on-screen analysis is shown for checking only.</p>
      )}
      <div className="report-cards">
        <ReportCard icon="doc" title="Rubric report (PDF)" detail="Tender details, eligibility table, technical score sheet, amendments before and after, ambiguities and validation notes.">
          <a className={`btn small ${ready ? '' : 'disabled'}`} href={ready ? `${API}/jobs/${jobId}/report.pdf` : undefined} aria-disabled={!ready}><Icon name="download" size={13} />Download</a>
          <button type="button" className="btn small ghost" disabled={!ready} onClick={() => setPreview(!preview)}>{preview ? 'Hide preview' : 'Preview'}</button>
        </ReportCard>
        <ReportCard icon="file" title="rubric.json" detail="The full structured output with per-row evidence, confidence and every validation note.">
          <a className={`btn small ${ready ? '' : 'disabled'}`} href={ready ? `${API}/jobs/${jobId}/rubric.json` : undefined} aria-disabled={!ready}><Icon name="download" size={13} />Download</a>
        </ReportCard>
        <ReportCard icon="list" title="Spreadsheet exports (CSV)" detail="Eligibility, technical score sheet and amendment changes, as shown on screen, for Excel.">
          <button type="button" className="btn small" disabled={!ready} onClick={() => downloadCsv(`${slug}-eligibility.csv`, eligibilityCsv(view))}>Eligibility</button>
          <button type="button" className="btn small" disabled={!ready || !view.technical.rows} onClick={() => downloadCsv(`${slug}-technical.csv`, technicalCsv(view))}>Technical</button>
          <button type="button" className="btn small" disabled={!ready || !view.amendments.changes.length} onClick={() => downloadCsv(`${slug}-amendments.csv`, amendmentsCsv(view))}>Amendments</button>
        </ReportCard>
        <ReportCard icon="printer" title="Full analysis for printing" detail="Every section on one page with all rows expanded; print it or save it as PDF from the browser.">
          <a className="btn small" href={href(['jobs', jobId, 'print'])} target="_blank" rel="noreferrer"><Icon name="external" size={13} />Open print view</a>
        </ReportCard>
      </div>
      {preview && ready && <iframe className="pdf-preview" title="Rubric report" src={`${API}/jobs/${jobId}/report.pdf#view=FitH`} />}

      <Panel title="How this analysis was produced">
        <dl className="kv">
          <div><dt>Extraction model</dt><dd>{ex.model || '—'}{ex.second_model ? ` · second opinion ${ex.second_model}` : ''}</dd></div>
          <div><dt>Page readers (scanned pages)</dt><dd>{Array.isArray(ex.ocr_models) ? ex.ocr_models.join(', ') : '—'}</dd></div>
          <div><dt>Tender text sent</dt><dd>{ex.context_mode ? humanize(ex.context_mode) : '—'}{ex.rfp_pages ? ` · ${ex.rfp_pages_sent ?? '?'} of ${ex.rfp_pages} RFP pages` : ''}</dd></div>
          <div><dt>Mode</dt><dd>{ex.mode || '—'}{ex.call_ceiling ? ` · up to ${ex.call_ceiling} calls` : ''}</dd></div>
          <div><dt>Model calls</dt><dd className="num">{calls.length}</dd></div>
          {Array.isArray(ex.pages_read_from_image) && <div><dt>Pages read from the image</dt><dd>{ex.pages_read_from_image.length ? ex.pages_read_from_image.map((p) => (typeof p === 'object' ? `${p.file || ''} p.${p.page}` : String(p))).join(', ') : 'None (all pages had typed text)'}</dd></div>}
          {metrics?.total_seconds && <div><dt>Processing time</dt><dd className="num">{fmtNum(metrics.total_seconds)} s</dd></div>}
          {job?.imported && <div><dt>Source</dt><dd><Chip tone="neutral">Imported rubric</Chip> {job.label}</dd></div>}
        </dl>
        {Array.isArray(ex.files) && ex.files.length > 0 && (
          <>
            <h4 className="sub-head">Files and how they were sorted</h4>
            <div className="table-wrap"><table className="grid">
              <thead><tr><th>File</th><th>Role</th><th>Sorted by</th></tr></thead>
              <tbody>{ex.files.map((f, i) => <tr key={i}><td>{f.name}</td><td>{humanize(ex.file_roles?.[f.name] || f.role || '')}</td><td className="small muted">{f.classified_by}</td></tr>)}</tbody>
            </table></div>
          </>
        )}
        {calls.length > 0 && (
          <Disclosure summary={`Model calls (${calls.length})`}>
            <div className="table-wrap"><table className="grid small">
              <thead><tr><th>Section</th><th>Purpose</th><th>Model</th><th>Finish</th><th>Outcome</th><th className="r">Tokens in / out</th></tr></thead>
              <tbody>{calls.map((c, i) => (
                <tr key={i}><td>{c.section || '—'}</td><td>{c.purpose}</td><td>{c.model || ex.model}</td><td>{c.finish_reason || '—'}</td><td>{c.outcome || '—'}</td>
                  <td className="r num">{c.usage ? `${c.usage.prompt_tokens ?? '?'} / ${c.usage.completion_tokens ?? '?'}` : '—'}</td></tr>
              ))}</tbody>
            </table></div>
          </Disclosure>
        )}
        {Array.isArray(ex.document_errors) && ex.document_errors.length > 0 && (
          <p className="notice"><Icon name="alert" size={14} />Document errors: {ex.document_errors.map((e) => (typeof e === 'object' ? JSON.stringify(e) : e)).join('; ')}</p>
        )}
      </Panel>
    </div>
  )
}
