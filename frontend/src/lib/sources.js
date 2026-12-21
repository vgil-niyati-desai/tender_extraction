// Source references: which file and page a row, change or note comes from.
import { asArray, str } from './format.js'

const FILE_RE = /([^\s,;]+\.(?:pdf|docx?|odt|rtf|html?|txt))/i

/** "02_SBD.pdf p.27", "p.47-48", "p.2 vs p.3", "Addendum p.1" -> [{file, page, pageEnd, label}] */
export function parseRef(ref, defaultFile = null) {
  const text = str(ref).trim()
  if (!text) return []
  const fileMatch = text.match(FILE_RE)
  const file = fileMatch ? fileMatch[1] : defaultFile
  const out = []
  for (const m of text.matchAll(/p(?:age|g)?\.?\s*(\d{1,4})(?:\s*[-–]\s*(\d{1,4}))?/gi)) {
    const page = Number(m[1])
    const pageEnd = m[2] ? Number(m[2]) : null
    out.push({ file, page, pageEnd, label: text })
  }
  if (!out.length) out.push({ file, page: null, pageEnd: null, label: text })
  return out
}

function key(r) {
  return `${r.file || ''}#${r.page || ''}`
}

/** A row's references: exact source spans first (file + page + the printed text), else its rfp_page. */
export function rowRefs(row, defaultFile = null) {
  const spans = asArray(row?.source_spans).filter((s) => s && (s.file || s.page))
  const out = []
  const seen = new Set()
  for (const s of spans) {
    const r = { file: s.file || defaultFile, page: Number(s.page) || null, pageEnd: null, quote: str(s.text),
      label: `${s.file ? `${s.file} ` : ''}p.${s.page}` }
    const k = key(r)
    if (seen.has(k)) {
      const prev = out.find((x) => key(x) === k)
      if (prev && r.quote) prev.quote = `${prev.quote}\n${r.quote}`
      continue
    }
    seen.add(k)
    out.push(r)
  }
  if (!out.length) {
    for (const r of parseRef(row?.rfp_page, defaultFile)) {
      if (!seen.has(key(r))) {
        seen.add(key(r))
        out.push({ ...r, quote: str(row?.source_quote) })
      }
    }
  }
  return out
}

export function refLabel(r, { short = false } = {}) {
  if (!r) return ''
  const page = r.page ? `p.${r.page}${r.pageEnd ? `–${r.pageEnd}` : ''}` : ''
  if (!r.file) return page || r.label || ''
  if (short) return page ? `${shortFile(r.file)} · ${page}` : shortFile(r.file)
  return page ? `${r.file} · ${page}` : r.file
}

export function shortFile(name) {
  const s = str(name)
  if (s.length <= 28) return s
  const dot = s.lastIndexOf('.')
  const ext = dot > 0 ? s.slice(dot) : ''
  return `${s.slice(0, 22)}…${ext}`
}
