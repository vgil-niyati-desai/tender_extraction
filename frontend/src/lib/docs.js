// Short document codes used everywhere a source is cited: RFP (or RFP1, RFP2), A1, A2 … for corrigenda, addenda and
// pre-bid replies in the order they were applied, N1, N2 … for notices. The full file name stays in tooltips and in
// the document legend.
import { asArray, asObject, ROLE_LABELS, str } from './format.js'

export function buildDocCodes(rubric, amendmentDocs = []) {
  const meta = asObject(rubric?.tender_meta)
  const extraction = asObject(rubric?.extraction)
  const roles = asObject(extraction.file_roles)
  const legend = []
  const codes = {}
  const base = asArray(meta.base_rfp_files).map(str).filter(Boolean)
  for (const f of asArray(extraction.files)) {
    if (f?.role === 'rfp' && f.name && !base.includes(f.name)) base.push(f.name)
  }
  base.forEach((file, i) => {
    const code = base.length === 1 ? 'RFP' : `RFP${i + 1}`
    codes[file] = code
    legend.push({ code, file, role: 'rfp', label: ROLE_LABELS.rfp })
  })
  let a = 0
  let n = 0
  for (const d of amendmentDocs) {
    if (!d.file || codes[d.file]) continue
    const role = d.role || roles[d.file] || 'amendment'
    const code = role === 'notice' ? `N${++n}` : `A${++a}`
    codes[d.file] = code
    legend.push({ code, file: d.file, role, label: ROLE_LABELS[role] || role, published: d.published || null })
  }
  for (const f of asArray(meta.corrigendum_files).map(str)) {
    if (f && !codes[f]) {
      const role = roles[f] || 'amendment'
      const code = role === 'notice' ? `N${++n}` : `A${++a}`
      codes[f] = code
      legend.push({ code, file: f, role, label: ROLE_LABELS[role] || role })
    }
  }
  const lower = Object.fromEntries(Object.entries(codes).map(([k, v]) => [k.toLowerCase(), v]))
  const defaultFile = base.length === 1 ? base[0] : null
  function codeOf(file) {
    if (!file) return defaultFile ? codes[defaultFile] : 'RFP'
    const k = String(file)
    return codes[k] || lower[k.toLowerCase()] || lower[k.toLowerCase().replace(/_converted\.pdf$/, '.docx')] || null
  }
  return { codes, legend, codeOf, defaultFile }
}

/** "RFP p.12", "A1 p.1", or a shortened file name when the file is not one of the tender's documents. */
export function refCode(ref, docs) {
  if (!ref) return ''
  const code = docs?.codeOf(ref.file) || (ref.file ? shorten(ref.file) : 'RFP')
  const page = ref.page ? ` p.${ref.page}${ref.pageEnd ? `–${ref.pageEnd}` : ''}` : ''
  return `${code}${page}`
}

export function refTitle(ref, docs) {
  if (!ref) return ''
  const file = ref.file || docs?.defaultFile || 'the base RFP'
  return `${file}${ref.page ? `, page ${ref.page}${ref.pageEnd ? `–${ref.pageEnd}` : ''}` : ''}`
}

function shorten(name) {
  const s = str(name).replace(/\.(pdf|docx?|html?|txt)$/i, '')
  return s.length > 16 ? `${s.slice(0, 14)}…` : s
}
