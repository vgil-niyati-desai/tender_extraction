import { useEffect, useMemo, useState } from 'react'
import { refLabel } from '../lib/sources.js'
import { Icon } from './ui.jsx'

const API = '/api'

/** The job input a reference cites (names match case-insensitively; no file named -> the single base RFP). */
export function resolveFile(files, ref, baseFiles = []) {
  if (!files) return null
  const list = files.files || []
  const want = ref?.file || (baseFiles.length === 1 ? baseFiles[0] : null)
  if (!want) {
    const rfps = list.filter((f) => f.role === 'rfp')
    return rfps.length === 1 ? rfps[0] : null
  }
  const lower = String(want).toLowerCase()
  return list.find((f) => f.name === want) || list.find((f) => f.name.toLowerCase() === lower)
    || list.find((f) => f.name.toLowerCase() === lower.replace(/\.(docx?|odt|rtf)$/, '_converted.pdf')) || null
}

export default function SourceViewer({ jobId, files, source, baseFiles, onClose }) {
  const file = useMemo(() => resolveFile(files, source, baseFiles), [files, source, baseFiles])
  const [page, setPage] = useState(source?.page || 1)
  const [img, setImg] = useState({ url: null, hits: null, error: '', loading: false })
  const [text, setText] = useState(null)
  const quote = source?.quote || ''

  useEffect(() => { setPage(source?.page || 1) }, [source])

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  useEffect(() => {
    if (!file || !file.page_images) return undefined
    let active = true
    let url = null
    setImg((s) => ({ ...s, loading: true, error: '' }))
    const q = page === source?.page ? quote.slice(0, 1100) : ''
    fetch(`${API}/jobs/${jobId}/files/${encodeURIComponent(file.name)}/pages/${page}.png?dpi=120${q ? `&q=${encodeURIComponent(q)}` : ''}`)
      .then(async (r) => {
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Page could not be shown (${r.status}).`)
        const hits = Number(r.headers.get('X-Highlight-Hits') || 0)
        url = URL.createObjectURL(await r.blob())
        if (active) setImg({ url, hits: q ? hits : null, error: '', loading: false })
      })
      .catch((e) => active && setImg({ url: null, hits: null, error: e.message, loading: false }))
    return () => { active = false; if (url) URL.revokeObjectURL(url) }
  }, [jobId, file, page, quote, source])

  useEffect(() => {
    if (!file || !file.text) return
    fetch(`${API}/jobs/${jobId}/files/${encodeURIComponent(file.name)}`).then((r) => r.text())
      .then((t) => setText(t.replace(/<script[\s\S]*?<\/script>/gi, ' ').replace(/<style[\s\S]*?<\/style>/gi, ' ').replace(/<[^>]+>/g, ' ').replace(/[ \t]+/g, ' ')))
      .catch(() => setText(''))
  }, [jobId, file])

  const pages = file?.pages || null
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-label="Source page" onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <p className="eyebrow">Source</p>
            <h3>{refLabel({ ...source, file: source?.file || file?.name })}</h3>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
        </header>
        {quote && (
          <div className="drawer-quote">
            <p className="eyebrow">Text cited by the rubric</p>
            <blockquote>{quote}</blockquote>
          </div>
        )}
        {!files && <p className="muted pad">Loading the job's files…</p>}
        {files && !file && (
          <p className="notice pad">
            <Icon name="info" size={14} /> {source?.file ? `“${source.file}” is not attached to this job` : 'No single source file is named for this reference'},
            so the page cannot be shown here. The reference and quote above are what the rubric records.
          </p>
        )}
        {file?.page_images && (
          <>
            <div className="drawer-tools">
              <button type="button" className="btn small" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ Prev</button>
              <span className="num">Page {page}{pages ? ` of ${pages}` : ''}</span>
              <button type="button" className="btn small" disabled={pages ? page >= pages : false} onClick={() => setPage(page + 1)}>Next ›</button>
              {img.hits !== null && (img.hits > 0
                ? <span className="chip chip-ok"><Icon name="check" size={12} />Quote highlighted</span>
                : <span className="chip chip-warn" title="The quote could not be located on the image (scanned page or different line breaks)">Quote not located on image</span>)}
              <a className="btn small ghost" href={`${API}/jobs/${jobId}/files/${encodeURIComponent(file.name)}#page=${page}`} target="_blank" rel="noreferrer">
                <Icon name="external" size={13} />Open PDF
              </a>
            </div>
            <div className="page-frame">
              {img.loading && <div className="page-loading">Rendering page…</div>}
              {img.error && <p className="notice pad">{img.error}</p>}
              {img.url && <img src={img.url} alt={`${file.name} page ${page}`} />}
            </div>
          </>
        )}
        {file?.text && text !== null && <pre className="source-text">{text.trim()}</pre>}
      </aside>
    </div>
  )
}
