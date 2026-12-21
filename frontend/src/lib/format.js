// Display helpers shared by the adapter and the components. Pure functions, no React.

export function isEmpty(value) {
  if (value === null || value === undefined) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0 || value.every(isEmpty)
  if (typeof value === 'object') return Object.keys(value).length === 0 || Object.values(value).every(isEmpty)
  return false
}

export function asArray(value) {
  return Array.isArray(value) ? value : []
}

export function asObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

export function str(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return JSON.stringify(value)
}

const ACRONYMS = { emd: 'EMD', mse: 'MSE', jv: 'JV', om: 'O&M', cmc: 'CMC', ld: 'LD', pct: '%', gst: 'GST', id: 'ID',
  l1: 'L1', rfp: 'RFP', qcbs: 'QCBS', oem: 'OEM', pq: 'PQ', tq: 'TQ', cv: 'CV', inr: 'INR', dlp: 'DLP' }

export const LABELS = {
  title: 'Title', authority: 'Authority', reference_no: 'Reference number', location: 'Location',
  work_location: 'Work location', executive_brief: 'Summary', original_submission_date: 'Original submission deadline',
  final_submission_date: 'Submission deadline', final_bid_open_date: 'Bid opening', original_bid_open_date: 'Original bid opening',
  tender_fee: 'Tender fee (document cost)', tender_processing_fee: 'Processing fee', processing_fee: 'Processing fee',
  emd_amount: 'EMD (bid security)', bid_validity_days: 'Bid validity', consortium_allowed: 'Consortium allowed',
  consortium_jv_allowed: 'Consortium / JV', estimated_value: 'Estimated value', contract_duration: 'Contract duration',
  pre_bid_meeting: 'Pre-bid meeting', submission_mode: 'Submission mode', mse_startup_relaxations: 'MSE / startup relaxations',
  performance_security: 'Performance security', scope_summary: 'Scope', domain_keywords: 'Domain keywords',
  other_fees: 'Other fees', lots: 'Lots', package_id: 'Package', contract_rate_type: 'Contract rate type',
  construction_period: 'Construction period', defects_liability_period: 'Defects liability period',
  contract_extension_option: 'Contract extension option', hard_copy_submission: 'Hard-copy submission',
  site_visit: 'Site visit', clarification_deadline: 'Clarification deadline', submission_channel: 'Submission channel',
  competition_scope: 'Competition scope', bid_security: 'Bid security', base_rfp_files: 'Base RFP files',
  corrigendum_files: 'Amendment files', type: 'Evaluation method', technical_weight: 'Technical weight',
  commercial_weight: 'Financial weight', min_technical_score: 'Minimum technical score',
  total_technical_marks: 'Total technical marks', normalize_technical: 'Technical scores normalised',
  commercial_formula: 'Financial score formula', price_basis: 'Price basis', category_minimums: 'Category minimums',
  score_decimals: 'Score rounding (decimals)', summary_rule: 'Evaluation rule (as extracted)', envelopes: 'Envelopes',
  l1_basis: 'L1 basis', evaluated_price_formula: 'Evaluated price formula', price_preferences: 'Price preferences',
  abnormally_low_bid_rule: 'Abnormally low bid rule', tie_break: 'Tie break', negotiation: 'Negotiation',
  qualitative_criteria: 'Qualitative criteria', stages: 'Evaluation stages', jv_rules: 'JV rules', winner_label: 'Winner',
  additional_performance_security: 'Additional performance security', retention_pct: 'Retention',
  liquidated_damages: 'Liquidated damages', warranty: 'Warranty', rate_contract: 'Rate contract',
  mobilisation_advance: 'Mobilisation advance', om: 'Operation & maintenance', penalties: 'Penalties', delivery: 'Delivery',
  extraction_warning: 'Extraction warning', state: 'State', district: 'District', date: 'Date', venue: 'Venue',
  allowed: 'Allowed', conditions: 'Conditions', amount: 'Amount', forms: 'Accepted forms', validity_days: 'Validity (days)',
  exemptions: 'Exemptions', mandatory: 'Mandatory', deadline: 'Deadline', contact: 'Contact', required: 'Required',
  what: 'What', portal: 'Portal', email: 'Email', subject_line: 'Subject line', period_days: 'Period (days)',
  locations: 'Locations', years: 'Years', uptime: 'Uptime', parts: 'Parts', validity: 'Validity',
  price_firmness: 'Price firmness', quantity_variation: 'Quantity variation', staff: 'Staff', trigger: 'Trigger',
  basis: 'Basis', cap: 'Cap', name: 'Name', contents: 'Contents', gate: 'Gate', timing: 'Timing',
  beneficiary: 'Beneficiary', margin_pct: 'Margin %', condition: 'Condition', expression: 'Expression',
  variables: 'Variables', min_percent: 'Minimum %', criterion_ids: 'Criteria', max_members: 'Max members',
  lead_share_pct: 'Lead share %', member_share_pct: 'Member share %', lead_execution_pct: 'Lead execution %',
  experience_split: 'Experience split', quantity: 'Quantity', emd: 'EMD', thresholds: 'Thresholds', id: 'ID',
  role: 'Role', count: 'Count', qualification: 'Qualification', experience_years: 'Experience (years)', max_age: 'Max age',
  capacity: 'Capacity', standard: 'Standard', alternatives: 'Alternatives', description: 'Description',
}

export function humanize(key) {
  if (LABELS[key]) return LABELS[key]
  const words = String(key).replace(/[_-]+/g, ' ').trim().split(/\s+/)
  const out = words.map((w) => ACRONYMS[w.toLowerCase()] || w.toLowerCase())
  const text = out.join(' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function fmtNum(n) {
  if (n === null || n === undefined || n === '') return ''
  const v = Number(n)
  if (!Number.isFinite(v)) return String(n)
  return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100)
}

export function num(n) {
  if (n === null || n === undefined || n === '' || typeof n === 'boolean') return null
  const v = Number(n)
  return Number.isFinite(v) ? v : null
}

const IN = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })

export function formatINR(value) {
  const v = num(value)
  return v === null ? '' : `₹${IN.format(v)}`
}

export function lakhCrore(value) {
  const v = num(value)
  if (v === null || v < 1e5) return ''
  if (v >= 1e7) return `₹${IN.format(Math.round((v / 1e7) * 100) / 100)} crore`
  return `₹${IN.format(Math.round((v / 1e5) * 100) / 100)} lakh`
}

/** A printed rupee amount with Indian grouping ("Rs.14,00,000/-") read back as lakh / crore, for a reading aid. */
export function amountHint(printed) {
  if (typeof printed !== 'string') return ''
  if (!/(₹|\brs\.?|\binr\b|rupees)/i.test(printed)) return ''
  if (/(lakh|lac|crore|\bcr\b|million|%)/i.test(printed)) return ''
  const m = printed.match(/(?:₹|\brs\.?|\binr\b|rupees)\s*[:.]?\s*(\d[\d,]*(?:\.\d+)?)/i)
  if (!m) return ''
  return lakhCrore(Number(m[1].replace(/,/g, '')))
}

const UNIT_WORDS = { INR_Cr: 'crore', INR_cr: 'crore', INR_Crore: 'crore', INR_Lakh: 'lakh', INR_lakh: 'lakh',
  INR_Lakhs: 'lakh', INR_Lac: 'lakh' }

function money(value, unit) {
  if (value === null || value === undefined || value === '') return ''
  if (unit && UNIT_WORDS[unit]) return `₹${fmtNum(value)} ${UNIT_WORDS[unit]}`
  if (unit === 'INR' || unit === 'Rs' || unit === '₹') {
    const hint = lakhCrore(value)
    return hint ? `${formatINR(value)} (${hint})` : formatINR(value)
  }
  return `${fmtNum(value)}${unit ? ` ${String(unit).replace(/_/g, ' ')}` : ''}`
}

/** One line for a numeric_rule (min value with its unit, years, period, alternatives). Empty when it says nothing. */
export function formatRule(rule) {
  const r = asObject(rule)
  const parts = []
  if (!isEmpty(r.min_value)) parts.push(`≥ ${money(r.min_value, r.unit)}`)
  else if (!isEmpty(r.value_abs)) parts.push(money(r.value_abs, r.unit))
  if (!isEmpty(r.max_value)) parts.push(`≤ ${money(r.max_value, r.unit)}`)
  if (r.metric && parts.length) parts[0] = `${humanize(r.metric)} ${parts[0]}`
  const years = asArray(r.years).filter((y) => !isEmpty(y))
  if (years.length) parts.push(years.join(', '))
  if (!isEmpty(r.period_years)) parts.push(`over ${fmtNum(r.period_years)} years`)
  const alts = asArray(r.alternatives).map((a) => {
    const x = asObject(a)
    const bits = []
    if (!isEmpty(x.count)) bits.push(`${fmtNum(x.count)} ×`)
    if (!isEmpty(x.pct_of_estimate)) bits.push(`${fmtNum(x.pct_of_estimate)}% of estimate`)
    if (!isEmpty(x.value_abs)) bits.push(money(x.value_abs, x.unit))
    else if (x.unit && !isEmpty(x.pct_of_estimate)) bits.push(String(x.unit).replace(/_/g, ' '))
    return bits.join(' ')
  }).filter(Boolean)
  if (alts.length) parts.push(`any of: ${alts.join(' / ')}`)
  return parts.join(' · ')
}

/** Figures printed in a requirement (amounts, years, percentages), verbatim, for scanning a table. */
export function figuresIn(text, limit = 3) {
  if (typeof text !== 'string') return []
  const re = /((?:₹|Rs\.?|INR)\s*\d[\d,]*(?:\.\d+)?\s*(?:\/-)?\s*(?:lakhs?|lacs?|crores?|cr\.?)?|\d[\d,]*(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?|cr\b)|\d+(?:\.\d+)?\s*%|\b\d{1,2}\s*(?:\(\w+\)\s*)?years?\b)/gi
  const out = []
  for (const m of text.matchAll(re)) {
    const f = m[0].replace(/\s+/g, ' ').trim()
    if (!out.includes(f)) out.push(f)
    if (out.length >= limit) break
  }
  return out
}

const MONTHS = { jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11 }

/** Day number (UTC days since epoch) of the first date in a printed value, or null. Used to compare and sort. */
export function dateKey(value) {
  if (typeof value !== 'string') return null
  const s = value.replace(/(\d)(st|nd|rd|th)\b/gi, '$1')
  let m = s.match(/\b(\d{4})-(\d{1,2})-(\d{1,2})/)
  if (m) return Date.UTC(+m[1], +m[2] - 1, +m[3]) / 864e5
  m = s.match(/\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b/)
  if (m) {
    let y = +m[3]
    if (y < 100) y += 2000
    return Date.UTC(y, +m[2] - 1, +m[1]) / 864e5
  }
  m = s.match(/\b(\d{1,2})[\s-]+([A-Za-z]{3,9})[,\s-]+(\d{2,4})\b/)
  if (m && MONTHS[m[2].slice(0, 3).toLowerCase()] !== undefined) {
    let y = +m[3]
    if (y < 100) y += 2000
    return Date.UTC(y, MONTHS[m[2].slice(0, 3).toLowerCase()], +m[1]) / 864e5
  }
  m = s.match(/\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b/)
  if (m && MONTHS[m[1].slice(0, 3).toLowerCase()] !== undefined) {
    return Date.UTC(+m[3], MONTHS[m[1].slice(0, 3).toLowerCase()], +m[2]) / 864e5
  }
  return null
}

/** Minutes after midnight for a time written in a tender date ("3:00 PM", "15:00 Hrs", "4 PM", "1500 hrs"), else null. */
export function timeOfDay(value) {
  if (typeof value !== 'string') return null
  const s = value.replace(/\b\d{4}-\d{1,2}-\d{1,2}\b/g, ' ').replace(/\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b/g, ' ')
  const ap = (h, mer) => {
    const m = String(mer || '').toLowerCase().replace(/\./g, '')
    if (m === 'pm' && h < 12) return h + 12
    if (m === 'am' && h === 12) return 0
    return h
  }
  let m = s.match(/\b(\d{1,2}):(\d{2})\s*(a\.?m\.?|p\.?m\.?)?/i)
  if (!m) m = s.match(/\b(\d{1,2})\.(\d{2})\s*(a\.?m\.?|p\.?m\.?|hrs|hours)/i)
  if (m) {
    const h = ap(+m[1], m[3]); const mi = +m[2]
    return h < 24 && mi < 60 ? h * 60 + mi : null
  }
  m = s.match(/\b(\d{1,2})\s*(a\.?m\.?|p\.?m\.?)(?![a-z])/i)
  if (m) { const h = ap(+m[1], m[2]); return h < 24 ? h * 60 : null }
  m = s.match(/\b([01]\d|2[0-3])([0-5]\d)\s*(hrs|hours)\b/i)
  if (m) return +m[1] * 60 + +m[2]
  return null
}

/** Compare two tender dates: day first; time only when both have one. Returns <0, 0, >0, or null if either has no date. */
export function compareMoments(a, b) {
  const da = dateKey(typeof a === 'string' ? a : null)
  const db = dateKey(typeof b === 'string' ? b : null)
  if (da === null || db === null) return null
  if (da !== db) return da - db
  const ta = timeOfDay(a)
  const tb = timeOfDay(b)
  return ta !== null && tb !== null ? ta - tb : 0
}

export function sameDate(a, b) {
  const x = dateKey(a)
  return x !== null && x === dateKey(b)
}

export const REASONS = {
  no_exact_span: 'Quote not found word for word on the page',
  unconfirmed_ocr: 'A scanned value was read by only one reader',
  no_clause_number: 'No clause number to anchor the row',
  clause_not_located: 'Clause could not be located in the document',
  number_not_in_clause: 'A number is not printed in the clause text',
  printed_max_mismatch: 'Marks differ from the printed maximum',
  total_mismatch: 'Technical marks do not add up to the stated total',
  slab_mark_not_by_label: 'Slab marks not printed next to their labels',
  group_mismatch: 'Sub-criteria marks do not add up to the criterion',
  flagged_by_validation: 'Flagged by validation',
  amendment_file_unknown: 'Amendment file not among the uploads',
  amendment_text_not_found: 'New text not found in the amendment',
  change_not_applied: 'Amendment not applied to the criterion',
  conflict: 'Documents give different values',
  inferred_no_evidence: 'Inferred; no supporting text found',
  method_not_in_text: 'Evaluation method not stated in the text',
  schedule_mismatch: 'Differs from the printed schedule',
  models_disagree: 'A second reading gives a different value',
}

export function reasonLabel(code) {
  return REASONS[code] || humanize(code)
}

export const STAGES = [
  { key: 'bid', label: 'Bid-stage eligibility', short: 'Bid stage' },
  { key: 'submission', label: 'Submission requirements', short: 'Submission' },
  { key: 'price_bid', label: 'Price bid', short: 'Price bid' },
  { key: 'later_stage', label: 'Later stage (on request)', short: 'Later stage' },
  { key: 'post_award', label: 'Post-award obligations', short: 'Post-award' },
]

export function stageLabel(key, short = true) {
  const s = STAGES.find((x) => x.key === key)
  return s ? (short ? s.short : s.label) : humanize(key || 'unspecified')
}

export const CATEGORY_GROUPS = [
  { key: 'financial', label: 'Financial capacity', cats: ['turnover', 'net_worth', 'profitability', 'bid_capacity', 'financial_strength', 'financials', 'financial_capacity'] },
  { key: 'experience', label: 'Experience & technical capacity', cats: ['experience_similar_works', 'technical_capacity'] },
  { key: 'resources', label: 'Personnel & equipment', cats: ['personnel', 'equipment', 'manpower_strength'] },
  { key: 'certification', label: 'Certifications & compliance', cats: ['certification', 'product_certification', 'spec_compliance', 'oem_authorization'] },
  { key: 'legal', label: 'Legal status & registration', cats: ['legal_entity', 'registration_class', 'tax_registration', 'portal_registration', 'local_presence'] },
  { key: 'integrity', label: 'Integrity & declarations', cats: ['blacklisting_debarment', 'conflict_of_interest', 'land_border_restriction'] },
  { key: 'security', label: 'Bid security & fees', cats: ['bid_security'] },
  { key: 'jv', label: 'Consortium / JV', cats: ['jv_consortium'] },
  { key: 'site', label: 'Site visit', cats: ['site_visit'] },
  { key: 'other', label: 'Other conditions', cats: [] },
]

export function categoryGroup(cat) {
  return CATEGORY_GROUPS.find((g) => g.cats.includes(cat)) || CATEGORY_GROUPS[CATEGORY_GROUPS.length - 1]
}

export const MODES = {
  deterministic_slab: { label: 'Slab', title: 'Marks follow a numeric or count slab' },
  cv_rubric: { label: 'CV', title: 'Key-expert CV marks' },
  document_llm: { label: 'Document', title: 'Judged from written content in the bid' },
  committee_hitl: { label: 'Committee', title: 'Depends on a presentation, demonstration, site visit or interview' },
}

export const ROLE_LABELS = { amendment: 'Corrigendum / amendment', prebid_replies: 'Pre-bid replies', notice: 'Notice',
  rfp: 'Base RFP', unlabelled: 'Unsorted' }

export function truncate(text, n = 160) {
  const s = str(text)
  return s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s
}

export function normText(s) {
  return str(s).toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '')
}

const STOP = new Set(['the', 'of', 'and', 'or', 'to', 'in', 'a', 'an', 'for', 'be', 'by', 'with', 'on', 'as', 'is', 'shall',
  'should', 'must', 'from', 'that', 'this', 'at', 'any', 'are', 'its', 'their', 'have', 'has', 'will'])

export function tokens(s) {
  return str(s).toLowerCase().normalize('NFKD').split(/[^a-z0-9]+/).filter((t) => t && !STOP.has(t))
}

export function similarity(a, b) {
  const x = new Set(tokens(a))
  const y = new Set(tokens(b))
  if (!x.size || !y.size) return 0
  let inter = 0
  for (const t of x) if (y.has(t)) inter += 1
  return inter / (x.size + y.size - inter)
}

function todayKey(now = new Date()) {
  return Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) / 864e5
}

/** Time left until a printed deadline: "12 days left", "closes today", "closed 3 days ago"; null when unreadable. */
export function countdown(printed, now = new Date()) {
  const k = dateKey(String(printed || ''))
  if (k === null) return null
  const d = k - todayKey(now)
  if (d < 0) return { text: `closed ${-d} ${-d === 1 ? 'day' : 'days'} ago`, tone: 'muted', days: d }
  if (d === 0) return { text: 'closes today', tone: 'bad', days: d }
  if (d <= 7) return { text: `${d} ${d === 1 ? 'day' : 'days'} left`, tone: 'bad', days: d }
  if (d <= 14) return { text: `${d} days left`, tone: 'warn', days: d }
  return { text: `${d} days left`, tone: 'info', days: d }
}
