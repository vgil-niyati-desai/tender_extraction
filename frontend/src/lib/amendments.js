// Amendment history: the documents in order, every change, and per-requirement histories
// (original -> amendment 1 -> amendment 2 -> current) so the history can be read without comparing documents.
//
// The rubric lists changes flat (corrigenda_changes). Changes about the same thing are joined into one "subject":
// - dates by what they set (submission deadline, bid opening, pre-bid, hard copy ...), read from the clause and
//   from the tender's own original / final dates;
// - criteria by the eligibility / technical row they change (the row's amendment_text, or its text containing the
//   change's before / after wording);
// - otherwise by wording: a later change whose 'before' is an earlier change's 'after' (a chain), or two documents
//   stating the same change (a pre-bid reply and the corrigendum that formalises it).
// Every change belongs to exactly one subject; nothing is merged away.
import { asArray, asObject, dateKey, normText, ROLE_LABELS, sameDate, similarity, str } from './format.js'

const DATE_KINDS = [
  { key: 'hard_copy', label: 'Hard-copy / physical submission', re: /hard\s*cop|physical|offline submission/i },
  { key: 'prebid', label: 'Pre-bid meeting', re: /pre[-\s]?bid/i },
  { key: 'clarification', label: 'Clarification / query deadline', re: /clarification|quer(y|ies)/i },
  { key: 'site_visit', label: 'Site visit', re: /site\s*visit/i },
  { key: 'opening', label: 'Bid opening', re: /open/i },
  { key: 'submission', label: 'Bid submission deadline', re: /submi|receipt|last\s*date|end\s*date|due\s*date|closing|deadline/i },
  { key: 'sale', label: 'Document download / sale', re: /sale|download|issue of/i },
]

const META_DATE = {
  submission: { current: 'final_submission_date', original: 'original_submission_date' },
  opening: { current: 'final_bid_open_date', original: 'original_bid_open_date' },
}

const FEE_FIELDS = [
  { field: 'emd_amount', re: /\bemd\b|earnest|bid security/i },
  { field: 'tender_processing_fee', re: /processing fee|portal fee|e-?procurement fee/i },
  { field: 'tender_fee', re: /tender fee|document fee|cost of (the )?(tender|bid|rfp)|bid document fee/i },
  { field: 'bid_validity_days', re: /validity/i },
  { field: 'performance_security', re: /performance (security|guarantee|bank guarantee)/i },
  { field: 'estimated_value', re: /estimated (cost|value)|project cost/i },
  { field: 'contract_duration', re: /contract (period|duration)|completion period/i },
]

function dateKind(change, meta) {
  const before = str(change.before)
  const after = str(change.after)
  const clause = str(change.clause_ref)
  const isDate = str(change.impact).toLowerCase() === 'date' || (dateKey(after) !== null && after.length < 60)
  if (!isDate) return null
  const kw = DATE_KINDS.find((k) => k.re.test(clause))
  if (kw && kw.key !== 'submission' && kw.key !== 'opening') return kw.key
  // the tender's own dates decide between submission and opening when the clause does not say
  for (const kind of ['submission', 'opening']) {
    const f = META_DATE[kind]
    if (sameDate(before, meta[f.original]) || sameDate(after, meta[f.current]) || sameDate(before, meta[f.current])) {
      if (!kw || kw.key === kind) return kind
    }
  }
  if (kw) return kw.key
  return str(change.impact).toLowerCase() === 'date' ? `date:${normText(clause).slice(0, 40) || 'other'}` : null
}

function rowText(row) {
  const slabs = asArray(row.slabs).map((s) => `${str(s?.label)} ${str(s?.marks)}`).join(' ')
  const parts = asArray(row.parts).map((p) => str(p?.requirement)).join(' ')
  return [row.title, row.requirement, row.requirement_before, row.description, row.source_quote, row.amendment_text,
    slabs, parts].map(str).join(' ')
}

function linkRow(change, rows) {
  const after = str(change.after)
  const before = str(change.before)
  const impact = str(change.impact).toLowerCase()
  const direct = rows.filter((r) => r.amendment_text && str(r.amendment_text) === after)
  if (direct.length === 1) return direct[0]
  const nb = normText(before)
  const na = normText(after)
  const hits = rows.filter((r) => {
    const t = normText(rowText(r))
    return (nb.length >= 20 && t.includes(nb)) || (na.length >= 20 && t.includes(na))
  })
  if (hits.length === 1) return hits[0]
  if (hits.length > 1) {
    const kindWanted = impact === 'technical' ? 'tq' : impact === 'eligibility' ? 'pq' : null
    const narrowed = kindWanted ? hits.filter((r) => r.__kind === kindWanted) : []
    if (narrowed.length === 1) return narrowed[0]
    const amended = hits.filter((r) => r.amended_by === change.source_file)
    if (amended.length === 1) return amended[0]
  }
  return null
}

class UnionFind {
  constructor(n) { this.p = Array.from({ length: n }, (_, i) => i) }
  find(i) { while (this.p[i] !== i) { this.p[i] = this.p[this.p[i]]; i = this.p[i] } return i }
  union(a, b) { const x = this.find(a); const y = this.find(b); if (x !== y) this.p[Math.max(x, y)] = Math.min(x, y) }
}

function similar(a, b) {
  if (!str(a).trim() || !str(b).trim()) return false
  const na = normText(a)
  const nb = normText(b)
  if (na.length >= 6 && na === nb) return true
  if (na.length >= 30 && nb.length >= 30 && (na.includes(nb) || nb.includes(na))) return true
  return similarity(a, b) >= 0.72
}

export function buildAmendments(rubric) {
  const meta = asObject(rubric?.tender_meta)
  const validation = asObject(rubric?.validation)
  const extraction = asObject(rubric?.extraction)
  const roles = asObject(extraction.file_roles)
  const changesRaw = asArray(rubric?.corrigenda_changes).filter((c) => c && typeof c === 'object')
  const rows = [
    ...asArray(rubric?.pq_criteria).filter(Boolean).map((r) => Object.assign(Object.create(null), r, { __kind: 'pq' })),
    ...asArray(rubric?.tq_criteria).filter(Boolean).map((r) => Object.assign(Object.create(null), r, { __kind: 'tq' })),
  ]

  // documents, in the order the pipeline applied them
  const order = []
  const docInfo = {}
  for (const o of asArray(validation.amendment_order)) {
    if (o?.file && !order.includes(o.file)) {
      order.push(o.file)
      docInfo[o.file] = { published: o.published || null, basis: str(o.basis) }
    }
  }
  for (const c of changesRaw) if (c.source_file && !order.includes(c.source_file)) order.push(c.source_file)
  for (const f of asArray(meta.corrigendum_files)) if (f && !order.includes(f)) order.push(f)
  const docs = order.map((file, i) => ({
    file, n: i + 1, label: `Amendment ${i + 1}`, role: roles[file] || 'amendment',
    roleLabel: ROLE_LABELS[roles[file] || 'amendment'] || roles[file], published: docInfo[file]?.published || null,
    basis: docInfo[file]?.basis || '', changes: [],
  }))
  const docByFile = Object.fromEntries(docs.map((d) => [d.file, d]))
  const unnamed = { file: null, n: docs.length + 1, label: 'Unattributed', role: 'amendment', roleLabel: 'No document named',
    published: null, basis: '', changes: [] }

  const changes = changesRaw.map((c, idx) => {
    const doc = docByFile[c.source_file] || unnamed
    const change = {
      idx, key: `chg-${idx}`, file: c.source_file || null, doc: doc.n, docLabel: doc.label, clause: str(c.clause_ref),
      before: c.before === null || c.before === undefined ? null : str(c.before), after: str(c.after),
      impact: str(c.impact || 'other').toLowerCase(), page: c.page || null, confidence: asObject(c.confidence),
      extractedBy: str(c.extracted_by), raw: c, subject: null, rowId: null, dateKind: dateKind(c, meta),
    }
    doc.changes.push(change)
    return change
  })
  if (unnamed.changes.length) docs.push(unnamed)

  for (const c of changes) {
    if (!c.dateKind && ['eligibility', 'technical', 'pq', 'tq', 'criteria', 'scope', 'other', 'boq', 'form', 'fee'].includes(c.impact)) {
      const row = linkRow(c.raw, rows)
      if (row) c.rowId = row.id
    }
  }

  const uf = new UnionFind(changes.length)
  const docOrder = (c) => c.doc * 10000 + c.idx
  const sorted = [...changes].sort((a, b) => docOrder(a) - docOrder(b))
  for (let i = 0; i < sorted.length; i += 1) {
    for (let j = i + 1; j < sorted.length; j += 1) {
      const a = sorted[i]
      const b = sorted[j]
      if (a.dateKind || b.dateKind) {
        if (a.dateKind && a.dateKind === b.dateKind) uf.union(a.idx, b.idx)
        continue
      }
      if (a.rowId && b.rowId) {
        if (a.rowId === b.rowId) uf.union(a.idx, b.idx)
        continue
      }
      const chain = b.before !== null && similar(b.before, a.after)
      const restated = a.before !== null && b.before !== null && similar(a.before, b.before) && (similar(a.after, b.after) || a.clause === b.clause)
      const sameAdded = a.before === null && b.before === null && similar(a.after, b.after)
      if (chain || restated || sameAdded) uf.union(a.idx, b.idx)
    }
  }

  const groups = new Map()
  for (const c of sorted) {
    const root = uf.find(c.idx)
    if (!groups.has(root)) groups.set(root, [])
    groups.get(root).push(c)
  }

  const rowById = Object.fromEntries(rows.map((r) => [r.id, r]))
  const subjects = []
  for (const list of groups.values()) {
    const id = `s${subjects.length + 1}`
    const first = list[0]
    const kind = first.dateKind ? (DATE_KINDS.find((k) => k.key === first.dateKind) || null) : null
    const rowId = list.find((c) => c.rowId)?.rowId || null
    const row = rowId ? rowById[rowId] : null
    const steps = []
    for (const c of list) {
      c.subject = id
      const prev = steps[steps.length - 1]
      const confirms = prev && similar(prev.after, c.after) && (kind ? sameDate(prev.after, c.after) || normText(prev.after) === normText(c.after) : true)
      steps.push({ ...c, confirms: Boolean(confirms) })
    }
    const metaFields = []
    if (first.dateKind && META_DATE[first.dateKind]) metaFields.push(META_DATE[first.dateKind].current, META_DATE[first.dateKind].original)
    if (!first.dateKind) {
      const text = `${first.clause} ${first.before || ''}`
      const fee = FEE_FIELDS.find((f) => f.re.test(text) && (first.impact === 'fee' || first.impact === 'other' || f.re.test(first.clause)))
      if (fee && !row) metaFields.push(fee.field)
    }
    let title = kind ? kind.label : row ? str(row.title) : first.clause || 'Change'
    if (!kind && first.dateKind) title = first.clause || 'Date change'
    const original = list.find((c) => c.before !== null)?.before ?? null
    let current = steps[steps.length - 1].after
    let metaCurrent = null
    if (first.dateKind && META_DATE[first.dateKind]) {
      metaCurrent = meta[META_DATE[first.dateKind].current] || null
    }
    const review = list.filter((c) => c.confidence?.status === 'review').length
    subjects.push({
      id, title, kind: first.dateKind ? 'date' : row ? (row.__kind === 'pq' ? 'eligibility' : 'technical') : 'text',
      dateKind: first.dateKind, impact: first.impact, rowId, rowKind: row?.__kind || null, metaFields,
      added: list[0].before === null, original, current, metaCurrent,
      metaDiffers: Boolean(metaCurrent && current && !sameDate(metaCurrent, current) && dateKey(current) !== null),
      steps, docs: [...new Set(list.map((c) => c.doc))], review, clause: first.clause,
    })
  }
  subjects.sort((a, b) => rank(a) - rank(b) || a.steps[0].idx - b.steps[0].idx)
  subjects.forEach((s, i) => {
    const newId = `s${i + 1}`
    for (const st of s.steps) changes[st.idx].subject = newId
    s.id = newId
  })

  const byRow = {}
  const byMeta = {}
  for (const s of subjects) {
    if (s.rowId && !byRow[s.rowId]) byRow[s.rowId] = s.id
    for (const f of s.metaFields) if (!byMeta[f]) byMeta[f] = s.id
  }

  const keyDates = asObject(validation.key_dates)
  const impacts = {}
  for (const c of changes) impacts[c.impact] = (impacts[c.impact] || 0) + 1

  return {
    docs, changes, subjects, byRow, byMeta, impacts,
    dropped: asArray(validation.dropped_changes),
    chains: { submission: asArray(keyDates.submission), opening: asArray(keyDates.opening) },
    orderBasis: [...new Set(docs.map((d) => d.basis).filter(Boolean))],
  }
}

const RANK = { date: 0, eligibility: 1, technical: 2, text: 3 }
function rank(s) {
  const kindOrder = { submission: 0, opening: 1 }
  return RANK[s.kind] * 100 + (s.kind === 'date' ? (kindOrder[s.dateKind] ?? 5) : 0)
}
