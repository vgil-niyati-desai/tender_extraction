// Bid / no-bid helpers built only from the view model (adapter.js) and the bid-desk state (desk.js).
// No tender-specific logic and nothing invented: every value shown comes from the rubric as extracted (and amended).
import { computeReadiness } from './desk.js'
import { countdown, figuresIn, num, str } from './format.js'
import { openingDateCheck } from './adapter.js'
import { walk } from './tqTree.js'

// ---------------------------------------------------------------- qualification thresholds

/** Which bid-stage criteria set a number or a hard condition, and how "hard" they are for triage (lower = harder). */
const THRESHOLD_KINDS = [
  { key: 'turnover', label: 'Turnover', test: (r) => /turnover/.test(r.metric) || r.category === 'turnover', rank: 1 },
  { key: 'net_worth', label: 'Net worth', test: (r) => /net_?worth/.test(r.metric) || /net_?worth/.test(r.category), rank: 2 },
  { key: 'experience_years', label: 'Experience', test: (r) => /years?_experience|experience_years|years_in/.test(r.metric), rank: 3 },
  { key: 'similar_work', label: 'Similar work', test: (r) => /project|work_value|similar|order_value|contract_value/.test(r.metric) || /experience_similar|similar_work/.test(r.category), rank: 4 },
  { key: 'profit', label: 'Profitability', test: (r) => /profit/.test(r.metric) || /profit/.test(r.category), rank: 5 },
  { key: 'certification', label: 'Certification', test: (r) => /certif|iso|cmmi/.test(r.category) || /cmmi|iso\b/i.test(r.title), rank: 6 },
  { key: 'team', label: 'Team / key roles', test: (r) => /personnel|manpower|staff|team/.test(r.category) || /personnel|manpower|staff/.test(r.metric), rank: 7 },
  { key: 'jv', label: 'JV / consortium', test: (r) => /jv|consortium/.test(r.category), rank: 8 },
  { key: 'registration', label: 'Registration / class', test: (r) => /registration|class|licen[cs]e/.test(r.category) && Boolean(r.value), rank: 9 },
]

/** One short line for a threshold value, as amended: the rule, derived figure or printed figures; else the wording. */
export function thresholdValue(row) {
  const v = row.rule || row.derived?.[0]?.text || (row.figures?.length ? row.figures.join(' · ') : '')
  // A rule with no comparator or amount ("over 5 years") says little on its own: lead with the figures printed
  // in the requirement itself, then the rule.
  if (row.rule && !/[≥≤₹%]|\d+\s*(crore|lakh|cr)/i.test(row.rule)) {
    const printed = figuresIn(row.currentRequirement || row.requirement).filter((f) => !row.rule.includes(f))
    if (printed.length) return `${printed.join(' · ')} · ${row.rule}`
  }
  if (v) return v
  const t = str(row.currentRequirement || row.requirement).trim()
  return t.length <= 90 ? t : ''
}

/**
 * Bid-stage, active eligibility rows that set a number or a hard condition. Returns
 * [{ id, title, kind, kindLabel, value, amended, rank }] in triage order (hardest first, then tender order).
 */
export function keyThresholds(view) {
  const rows = (view?.eligibility?.rows || []).filter((r) => r.stage === 'bid' && !r.inactive)
  const out = []
  for (const row of rows) {
    const metric = str(row.ruleRaw?.metric).toLowerCase()
    const value = thresholdValue(row)
    const probe = { metric, category: str(row.category).toLowerCase(), title: str(row.title), value }
    const kind = THRESHOLD_KINDS.find((k) => k.test(probe))
    if (!kind) continue
    const hasNumber = Boolean(row.rule || row.derived?.length || row.figures?.length)
    if (!hasNumber && !['jv', 'certification', 'team'].includes(kind.key)) continue
    out.push({ id: row.id, title: row.title || kind.label, kind: kind.key, kindLabel: kind.label, value: value || row.title,
      amended: Boolean(row.subject || row.amendedBy), rank: kind.rank, index: row.index ?? 0 })
  }
  // JV / consortium: one entry, valued by the single verdict (never the raw row text, which can read both ways)
  const firstJv = out.findIndex((t) => t.kind === 'jv')
  if (firstJv >= 0) {
    const jv = jvVerdict(view)
    out[firstJv] = { ...out[firstJv], id: jv.rowId || out[firstJv].id, value: jv.label, amended: jv.amended, unclear: jv.verdict === 'unclear', conditions: jv.conditions }
    for (let i = out.length - 1; i > firstJv; i -= 1) if (out[i].kind === 'jv') out.splice(i, 1)
  }
  return out.sort((a, b) => a.rank - b.rank || a.index - b.index)
}

/** The 1–2 hardest numeric thresholds, for home cards. */
export function hardestThresholds(view, n = 2) {
  return keyThresholds(view)
    .filter((t) => /[≥≤]|₹/.test(t.value) && !/≥\s*₹?\s*0(\s|$|·)/.test(t.value))
    .slice(0, n)
}

// ---------------------------------------------------------------- points to check, placed on rows

const pageNum = (p) => {
  const m = String(p ?? '').match(/\d+/)
  return m ? Number(m[0]) : null
}
const norm = (s) => str(s).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim()

function rowPages(row) {
  const pages = new Set()
  for (const r of row?.refs || row?.detail?.refs || []) if (r.page) pages.add(Number(r.page))
  return pages
}

/** True when two texts share a long enough run of words (the ambiguity's quote appears in the row's text). */
function overlaps(quote, text) {
  const q = norm(quote)
  const t = norm(text)
  if (!q || !t) return false
  if (t.includes(q) || (t.length > 40 && q.includes(t))) return true
  const words = q.split(' ')
  for (let i = 0; i + 8 <= words.length; i += 4) if (t.includes(words.slice(i, i + 8).join(' '))) return true
  return false
}

/**
 * Every point to check (unclear/conflicting clauses + items to read on the source page), each placed on the
 * eligibility / technical / amendment row it affects when the data links them, else left at tender level.
 * Returns { byRow: { [rowId]: point[] }, bySubject: { [amendmentSubjectId]: point[] }, tender: point[], all: point[] }.
 * point = { key, kind: 'unclear' | 'read', text, page, refs, target: { section, focus } }
 */
export function placePoints(view) {
  const byRow = {}
  const bySubject = {}
  const tender = []
  const all = []
  const pq = view?.eligibility?.rows || []
  const tq = []
  if (view?.technical?.tree) walk(view.technical.tree, (n) => { if (n.row) tq.push(n) })
  const add = (map, id, p) => { (map[id] ||= []).push(p) }

  // unclear / conflicting clauses (rubric.ambiguities): match by page AND quoted text
  ;(view?.review?.ambiguities || []).forEach((a, i) => {
    const page = pageNum(a.page)
    const p = { key: `amb-${i}`, kind: 'unclear', text: str(a.issue), quote: str(a.quote), page: str(a.page), origin: str(a.origin), target: null }
    const pqHit = pq.find((r) => (page === null || rowPages(r).has(page)) && (overlaps(a.quote, r.quote) || overlaps(a.quote, r.currentRequirement) || overlaps(a.quote, r.requirement)))
    const tqHit = !pqHit && tq.find((n) => (page === null || rowPages(n.detail).has(page)) && (overlaps(a.quote, n.detail?.quote) || overlaps(a.quote, n.detail?.description)))
    if (pqHit) { p.target = { section: 'eligibility', focus: pqHit.id }; p.rowId = pqHit.id; add(byRow, pqHit.id, p) }
    else if (tqHit) { p.target = { section: 'technical', focus: tqHit.id }; p.rowId = tqHit.id; add(byRow, tqHit.id, p) }
    else { p.target = { section: 'documents' }; tender.push(p) }
    all.push(p)
  })

  // items to read on the source page (confidence_summary.review_items): the data names the row
  for (const it of view?.review?.items || []) {
    const p = { key: it.key, kind: 'read', text: it.title, reasons: it.reasons, page: it.page, refs: it.refs, target: it.target || { section: 'documents' } }
    if (it.section === 'eligibility' && pq.some((r) => r.id === it.item)) { p.rowId = it.item; add(byRow, it.item, p) }
    else if (it.section === 'technical' && tq.some((n) => n.id === it.item)) { p.rowId = it.item; add(byRow, it.item, p) }
    else if (it.section === 'amendments' && it.target?.focus) add(bySubject, it.target.focus, p)
    else tender.push(p)
    all.push(p)
  }
  return { byRow, bySubject, tender, all,
    unclearCount: all.filter((p) => p.kind === 'unclear').length, readCount: all.filter((p) => p.kind === 'read').length }
}

// ---------------------------------------------------------------- deadline / closed

/** Submission deadline state from the final (amended) deadline. Day-level, like `countdown`. */
export function deadlineState(meta, now = new Date()) {
  const finalSub = str(meta?.final_submission_date) || null
  const cd = finalSub ? countdown(finalSub, now) : null
  if (!cd) return { known: false, closed: false, days: null, text: finalSub ? 'Deadline date not readable' : 'Deadline not stated', value: finalSub }
  return { known: true, closed: cd.days < 0, days: cd.days, text: cd.text, tone: cd.tone, value: finalSub }
}

// ---------------------------------------------------------------- estimated technical score

/** VGIL's self-scores added up, against the tender's maximum and minimum. */
/** The method gives technical marks a part, and no row of the marks table was read: it is to be looked for, not denied. */
export function marksNotFound(view) {
  const m = view?.method || {}
  const given = ['technical_weight', 'total_technical_marks', 'min_technical_score'].some((k) => num(m[k]) > 0)
  return !(view?.technical?.tree || []).length && (given || /Q\s*C\s*B\s*S|CQCC|\bQBS\b|quality|combined/i.test(str(m.type)))
}
export const MARKS_NOT_FOUND = 'The marks table was not found. Look for it in the tender.'

export function estimatedScore(view, desk) {
  const t = computeReadiness(view, desk).technical
  const max = t.statedTotal ?? null
  const min = t.minTech
  const unscored = Math.max(0, t.leafCount - t.scoredCount)
  let verdict = 'none'
  if (t.scoredCount > 0 && min !== null) verdict = t.selfScore >= min ? (unscored ? 'on_track' : 'qualifies') : (unscored ? 'short_so_far' : 'below')
  return { score: t.selfScore, max, min, scored: t.scoredCount, items: t.leafCount, unscored, verdict, hasTechnical: t.leafCount > 0 }
}

// ---------------------------------------------------------------- technical group names

/** A real name for a technical group: the printed title, else derived from its children ("Experience (B1–B3)"). */
export function groupName(node) {
  if (!node || node.kind !== 'group') return node?.title || ''
  const kids = node.children || []
  const range = kids.length > 1 && kids[0].serial && kids.at(-1).serial ? ` (${kids[0].serial}–${kids.at(-1).serial})` : ''
  const synthetic = !node.row && /^Criterion\s/.test(str(node.title))
  if (!synthetic) return `${node.title}${range && !node.title.includes(range.trim()) ? range : ''}`
  const words = kids.map((k) => str(k.fullTitle || k.title).split(/\s+/))
  let common = []
  if (words.length) {
    for (let i = 0; i < words[0].length; i += 1) {
      const w = words[0][i]
      if (words.every((ws) => ws[i] && ws[i].toLowerCase() === w.toLowerCase())) common.push(w)
      else break
    }
  }
  common = common.join(' ').replace(/[\s\-–:,/]+(of|in|for|and|the|to)?$/i, '').trim()
  return common ? `${common}${range}` : `Items${range || ` ${node.serial}`}`
}

// ---------------------------------------------------------------- "as per Section X" references

/** Page refs for a printed section number ("2.3") when some extracted row's clause starts at that section. */
export function sectionRefs(view, sectionNo) {
  const s = str(sectionNo).trim()
  if (!s) return []
  const esc = s.replace(/\./g, '\\.')
  const head = new RegExp(`(^|\\n)\\s*(section\\s+)?${esc}\\b`, 'i')
  const rows = [...(view?.eligibility?.rows || [])]
  if (view?.technical?.tree) walk(view.technical.tree, (n) => { if (n.detail) rows.push({ clauseText: n.detail.clauseText, refs: n.detail.refs, pageCitedByModel: n.detail.pageCitedByModel }) })
  const hit = rows.find((r) => head.test(str(r.clauseText)) && r.refs?.length)
  if (!hit) return []
  // The matched clause may have been moved to an amendment; the section itself starts in the base RFP. Prefer the
  // base RFP page the extraction cited for it, then the amendment page.
  const base = view?.documents?.base || []
  const inBase = hit.refs.filter((r) => base.includes(r.file))
  if (inBase.length) return inBase.slice(0, 1)
  const cited = Number(String(hit.pageCitedByModel || '').match(/\d+/)?.[0]) || null
  return base.length === 1 && cited ? [{ file: base[0], page: cited, label: `${base[0]} p.${cited}` }, hit.refs[0]] : hit.refs.slice(0, 1)
}

/** "as per Section 2.3" → "2.3" (first reference in the text), else null. */
export function referencedSection(text) {
  const m = str(text).match(/\b(?:as\s+per|refer(?:\s+to)?|see|given\s+in|mentioned\s+in)\s+(?:section|clause|para(?:graph)?)\s+([0-9]+(?:\.[0-9]+)*)/i)
  return m ? m[1] : null
}

// ---------------------------------------------------------------- needs attention / still open

/**
 * Everything a reviewer should look at before deciding, each with where it is resolved.
 * item = { key, tone: 'bad' | 'warn' | 'info', text, section, focus? }
 */
export function attentionItems(view, desk, now = new Date()) {
  const out = []
  const meta = view?.meta || {}
  const dl = deadlineState(meta, now)
  if (dl.known) {
    if (dl.closed) out.push({ key: 'deadline', tone: 'bad', text: `Submission deadline has passed (${dl.value}, ${dl.text})`, section: 'dates', focus: 'final_submission_date' })
    else if (dl.days <= 7) out.push({ key: 'deadline', tone: 'bad', text: `Submission deadline ${dl.text === 'closes today' ? 'is today' : `in ${dl.days} ${dl.days === 1 ? 'day' : 'days'}`} (${dl.value})`, section: 'dates', focus: 'final_submission_date' })
    else if (dl.days <= 14) out.push({ key: 'deadline', tone: 'warn', text: `Submission deadline in ${dl.days} days (${dl.value})`, section: 'dates', focus: 'final_submission_date' })
  } else {
    out.push({ key: 'deadline', tone: 'warn', text: dl.text, section: 'dates' })
  }
  const opening = openingDateCheck(meta)
  if (opening?.flag) out.push({ key: 'opening', tone: 'warn', text: 'Bid opening date needs verifying', section: 'dates', focus: 'final_bid_open_date' })
  const jv = jvVerdict(view)
  if (jv.verdict === 'unclear') out.push({ key: 'jv', tone: 'warn', text: 'JV / consortium rule is unclear: verify in the tender', section: 'dates', focus: 'consortium' })
  const changes = view?.amendments?.changes?.length || 0
  if (changes) out.push({ key: 'amendments', tone: 'info', text: `${changes} ${changes === 1 ? 'change' : 'changes'} from amendments and pre-bid replies`, section: 'amendments' })
  const pts = placePoints(view)
  if (pts.unclearCount) out.push({ key: 'unclear', tone: 'warn', text: `${pts.unclearCount} unclear or conflicting ${pts.unclearCount === 1 ? 'clause' : 'clauses'}`, section: 'documents', focus: 'points' })
  if (pts.readCount) out.push({ key: 'read', tone: 'info', text: `${pts.readCount} ${pts.readCount === 1 ? 'item' : 'items'} to read on the source page`, section: 'documents', focus: 'points' })
  return out
}

/** Bid decision "Still open": attention items plus the bid desk's own open work. */
export function stillOpen(view, desk, now = new Date()) {
  const r = computeReadiness(view, desk)
  const est = estimatedScore(view, desk)
  const out = []
  if (r.eligibility.notMet) out.push({ key: 'not_met', tone: 'bad', text: `${r.eligibility.notMet} bid-stage ${r.eligibility.notMet === 1 ? 'requirement' : 'requirements'} we don't meet`, section: 'eligibility' })
  if (r.eligibility.needDoc) out.push({ key: 'need_doc', tone: 'warn', text: `${r.eligibility.needDoc} ${r.eligibility.needDoc === 1 ? 'requirement needs' : 'requirements need'} a document`, section: 'eligibility' })
  if (r.eligibility.unchecked) out.push({ key: 'unchecked', tone: 'info', text: `${r.eligibility.unchecked} of ${r.eligibility.total} bid-stage requirements not marked yet`, section: 'eligibility' })
  if (est.hasTechnical && est.unscored) out.push({ key: 'unscored', tone: 'info', text: `${est.unscored} of ${est.items} technical items without a self-score`, section: 'technical' })
  if (est.verdict === 'below') out.push({ key: 'below_min', tone: 'bad', text: `Estimated technical score ${num(est.score)} is below the minimum ${est.min}`, section: 'technical' })
  else if (est.verdict === 'short_so_far') out.push({ key: 'below_min', tone: 'warn', text: `Estimated technical score ${num(est.score)} is short of the minimum ${est.min} so far`, section: 'technical' })
  return [...out, ...attentionItems(view, desk, now)]
}

// ---------------------------------------------------------------- JV / consortium

const JV_FIELDS = ['consortium_jv_allowed', 'consortium_allowed']
const JV_NEG = /\b(?:not|never)\s+(?:be\s+)?(?:allowed|permitted|permissible|accepted|acceptable|entertained|considered|eligible)\b|\bno\s+(?:joint\s+ventures?|jvs?|consorti(?:um|a)s?)\b|\b(?:prohibited|disallowed)\b|\bshall\s+not\s+(?:be\s+)?(?:a\s+)?(?:allowed|permitted|accepted|submit[^.]*\b(?:jv|joint\s+venture|consorti))/gi
const JV_POS = /\b(?:allowed|permitted|permissible|acceptable|accepted)\b|\blead\s+(?:member|partner)\b|\b(?:jv|joint\s+venture|consortium)\s+(?:partners?|members?)\s+(?:must|shall|should)\b|\bin\s+(?:the\s+)?case\s+of\s+(?:a\s+)?(?:jv|joint\s+venture|consortium)\b|\bmembers?\s+of\s+(?:the\s+)?(?:jv|joint\s+venture|consortium)\b|\blimited\s+to\s+\S+\s+(?:\(\w+\)\s+)?(?:firms|members|partners)\b|\bmay\s+(?:participate|bid|apply|submit)[^.;]*\b(?:jv|joint\s+venture|consorti)/i

function jvFromField(v) {
  if (typeof v === 'boolean') return { allowed: v, conditions: '' }
  if (v && typeof v === 'object' && typeof v.allowed === 'boolean') return { allowed: v.allowed, conditions: str(v.conditions) }
  if (typeof v === 'string') {
    const p = jvFromText(v)
    return p === true || p === false ? { allowed: p, conditions: '' } : null
  }
  return null
}

/** Polarity of a JV/consortium text: true (allowed), false (not allowed), 'mixed' (says both) or null (doesn't say). */
export function jvFromText(text) {
  const all = str(text)
  if (!all.trim()) return null
  // Only the sentences about JVs / consortia count ("Sub-contracting is not permitted" says nothing about JVs).
  const parts = all.split(/(?<=[.;])\s+|\s+(?=\(?[a-z]\)\s|\(?[ivx]+\)\s)/i)
  const about = parts.filter((x) => /\b(?:jv|jvs|joint\s+ventures?|consorti(?:um|a|ums))\b/i.test(x))
  const t = (about.length ? about : parts).join(' ')
  const neg = JV_NEG.test(t)
  JV_NEG.lastIndex = 0
  const rest = t.replace(JV_NEG, ' ')
  JV_NEG.lastIndex = 0
  const pos = JV_POS.test(rest)
  if (neg && pos) return 'mixed'
  if (neg) return false
  if (pos) return true
  return null
}

/**
 * One verdict for "can bidders form a JV / consortium?", from the structured field first, then the bid-stage
 * JV/consortium eligibility rows (as amended). Never guesses: missing, mixed or conflicting signals → 'unclear'.
 * { verdict: 'allowed' | 'not_allowed' | 'unclear', label, conditions, reason, refs, amended, rowId }
 */
export function jvVerdict(view) {
  const meta = view?.meta || {}
  const facts = view?.submission || []
  const fields = JV_FIELDS.map((k) => ({ key: k, parsed: jvFromField(meta[k]), fact: facts.find((f) => f.key === k) || null }))
    .filter((f) => meta[f.key] !== undefined && meta[f.key] !== null)
  const definite = fields.filter((f) => f.parsed)
  const fieldConflict = new Set(definite.map((f) => f.parsed.allowed)).size > 1
  const field = definite[0] || null

  const rows = (view?.eligibility?.rows || []).filter((r) => r.stage === 'bid' && !r.inactive && /jv|consort/i.test(r.category))
  const rowSignals = rows.map((r) => ({ row: r, p: jvFromText(`${r.title}. ${r.currentRequirement || r.requirement}`) }))
  const rowDefinite = rowSignals.filter((s) => s.p === true || s.p === false)
  const rowValues = new Set(rowDefinite.map((s) => s.p))
  const rowValue = rowValues.size === 1 ? [...rowValues][0] : rowValues.size > 1 ? 'mixed' : (rowSignals.some((s) => s.p === 'mixed') ? 'mixed' : null)
  const rowHit = rowDefinite[0] || rowSignals.find((s) => s.p === 'mixed') || null

  const amended = rows.some((r) => r.subject || r.amendedBy) || fields.some((f) => f.fact?.subject)
  const refs = [...(rowHit?.row.refs || []), ...(field?.fact?.sources || [])].filter((r, i, a) => a.findIndex((x) => x.file === r.file && x.page === r.page) === i).slice(0, 2)
  const base = { amended, refs, rowId: rowHit?.row.id || rows[0]?.id || null, conditions: '' }
  const unclear = (reason) => ({ ...base, verdict: 'unclear', label: 'Unclear — verify in the tender', reason })

  if (!field && rowValue === null && !rows.length && !fields.length) return { ...unclear('The tender data does not say whether a JV or consortium may bid.'), stated: false }
  if (fieldConflict) return unclear('The extracted fields disagree on whether a JV or consortium may bid.')
  let allowed = null
  if (field) {
    allowed = field.parsed.allowed
    if (rowValue === true || rowValue === false) {
      if (rowValue !== allowed) return unclear(`The eligibility condition says ${rowValue ? 'allowed' : 'not allowed'}, the tender details say ${allowed ? 'allowed' : 'not allowed'}.`)
    }
  } else if (rowValue === true || rowValue === false) {
    allowed = rowValue
  } else {
    return unclear(rowValue === 'mixed' ? 'The eligibility condition reads both ways.' : 'The tender data does not say whether a JV or consortium may bid.')
  }
  let conditions = ''
  if (allowed) {
    conditions = field?.parsed.conditions || ''
    if (!conditions) {
      const r = rowDefinite.find((s) => s.p === true)?.row
      const t = str(r?.currentRequirement || r?.requirement).trim()
      if (t && !/^allowed\.?$/i.test(t)) conditions = t
    }
  }
  return { ...base, verdict: allowed ? 'allowed' : 'not_allowed', label: allowed ? 'Allowed' : 'Not allowed', conditions, reason: '' }
}
