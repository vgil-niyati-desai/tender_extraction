// Rubric JSON -> view model for the analysis screens. Pure and defensive: any field may be missing, null or of an
// unexpected type, and a rubric without technical rows, amendments or tender details must still produce a full view.
// Fields the screens do not lay out explicitly are kept in `extra` lists, so nothing extracted is hidden.
import { buildAmendments } from './amendments.js'
import { buildDocCodes } from './docs.js'
import {
  amountHint, compareMoments, asArray, asObject, categoryGroup, CATEGORY_GROUPS, dateKey, figuresIn, formatRule, humanize, isEmpty,
  lakhCrore, normText, num, sameDate, STAGES, str,
} from './format.js'
import { parseRef, rowRefs } from './sources.js'
import { buildTree, summarise, walk } from './tqTree.js'

const PQ_SHOWN = new Set(['id', 'rfp_sl_no', 'title', 'requirement', 'requirement_before', 'evidence_required', 'rfp_page',
  'amended_by', 'amendment_text', 'numeric_rule', 'source_quote', 'quote_by_model', 'stage', 'category',
  'applies_to_bidder_type', 'applies_to_lot', 'applies_if', 'status', 'clause_text', 'source_spans', 'evidence_status',
  'verification_status', 'confidence', 'parts', 'personnel', 'equipment', 'certifications', 'formula', 'derived_values',
  'updation_rule', 'counting_rules', 'needs_review', 'harvested', 'page_cited_by_model', 'search_keywords', 'check_type',
  'source_file'])
const TQ_SHOWN = new Set(['id', 'rfp_sl_no', 'sub_no', 'title', 'description', 'evidence_required', 'max_marks', 'rfp_page',
  'evaluation_mode', 'search_keywords', 'slabs', 'source_quote', 'quote_by_model', 'source_spans', 'evidence_status',
  'verification_status', 'confidence', 'clause_text', 'marks_per_unit', 'unit', 'cap', 'group_mismatch', 'is_group',
  'group_max', 'qualitative', 'page_cited_by_model', 'amendment_text', 'amended_by', 'requirement_before', 'needs_review'])

function extra(row, shown) {
  return Object.entries(asObject(row)).filter(([k, v]) => !shown.has(k) && !k.startsWith('__') && !isEmpty(v))
}

function confidenceOf(row) {
  const c = asObject(row?.confidence)
  const status = c.status || (row?.needs_review ? 'review' : row?.evidence_status ? 'verified' : 'unknown')
  return { status, reasons: asArray(c.reasons).map(str) }
}

function locationText(loc) {
  if (isEmpty(loc)) return ''
  if (typeof loc === 'string') return loc
  const o = asObject(loc)
  return [o.district, o.city, o.state].filter((x) => !isEmpty(x)).map(str).join(', ') || str(loc)
}

function defaultFile(meta) {
  const base = asArray(meta.base_rfp_files).filter(Boolean)
  return base.length === 1 ? base[0] : null
}

function splitAmendedRequirement(requirement, originalSnippet, currentSnippet) {
  const req = str(requirement).trim()
  const origNorm = normText(originalSnippet)
  const currNorm = normText(currentSnippet)
  if (!req || origNorm.length < 12 || currNorm.length < 12 || origNorm === currNorm) {
    return { current: req, removedOriginal: '' }
  }
  const reqNorm = normText(req)
  if (!reqNorm.includes(origNorm) || !reqNorm.includes(currNorm)) {
    return { current: req, removedOriginal: '' }
  }
  // Split into sentences and drop any sentence that only restates the superseded original phrase.
  const sentences = req.match(/[^.!?\n]+(?:[.!?]+|\n+|$)/g) || [req]
  const kept = []
  const dropped = []
  for (const s of sentences) {
    const sn = normText(s)
    if (sn.includes(origNorm) && !sn.includes(currNorm)) dropped.push(s.trim())
    else kept.push(s.trim())
  }
  if (!kept.length || !dropped.length) return { current: req, removedOriginal: '' }
  return { current: kept.join(' ').trim(), removedOriginal: dropped.join(' ').trim() }
}

function pqRow(row, index, ctx) {
  const rule = formatRule(row.numeric_rule)
  const derived = asArray(row.derived_values).filter((d) => d && typeof d === 'object').map((d) => ({
    rule: str(d.rule), formula: str(d.formula), value: num(d.value_inr), lot: d.lot ?? null,
    text: num(d.value_inr) !== null ? `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 }).format(d.value_inr)}${lakhCrore(d.value_inr) ? ` (${lakhCrore(d.value_inr)})` : ''}` : '',
  }))
  const status = str(row.status || 'active')
  const id = str(row.id || `PQ row ${index + 1}`)
  const stage = STAGES.some((s) => s.key === row.stage) ? row.stage : (row.stage ? str(row.stage) : 'bid')
  const subjectId = ctx.am.byRow[row.id] || null
  const subjectObj = subjectId ? ctx.am.subjects.find((s) => s.id === subjectId) || null : null
  const origPhrase = str(row.requirement_before) || (subjectObj && !subjectObj.added ? str(subjectObj.original) : '')
  const currPhrase = str(row.amendment_text) || (subjectObj ? str(subjectObj.current) : '')
  const split = splitAmendedRequirement(row.requirement, origPhrase, currPhrase)
  const partsAll = asArray(row.parts).filter((p) => p && typeof p === 'object')
  const origNorm = normText(origPhrase)
  const currNorm = normText(currPhrase)
  const partsActive = []
  const partsSuperseded = []
  for (const p of partsAll) {
    const pn = normText(p.requirement)
    if (origNorm.length >= 12 && currNorm.length >= 12 && origNorm !== currNorm && pn.includes(origNorm) && !pn.includes(currNorm)) {
      partsSuperseded.push(p)
    } else {
      partsActive.push(p)
    }
  }
  const originalRequirement = str(row.requirement_before) || split.removedOriginal || (subjectObj && !subjectObj.added ? str(subjectObj.original) : '')
  const amendedByFile = str(row.amended_by) || (subjectObj?.steps?.length ? str(subjectObj.steps[subjectObj.steps.length - 1].file) : '')
  const amendedByCode = amendedByFile ? (ctx.docs?.codeOf(amendedByFile) || amendedByFile) : ''
  return {
    kind: 'pq', id, index, serial: str(row.rfp_sl_no), title: str(row.title), requirement: str(row.requirement),
    currentRequirement: split.current || str(row.requirement),
    originalRequirement: originalRequirement && normText(originalRequirement) !== normText(split.current || row.requirement) ? originalRequirement : '',
    requirementBefore: str(row.requirement_before), amendmentText: str(row.amendment_text), amendedBy: str(row.amended_by),
    amendedByCode,
    evidence: str(row.evidence_required), stage, category: str(row.category || 'other'),
    group: categoryGroup(row.category).key, status, inactive: status !== 'active',
    appliesTo: asArray(row.applies_to_bidder_type).map(str).filter((x) => x && x !== 'all'),
    lots: asArray(row.applies_to_lot).map(str).filter(Boolean), appliesIf: str(row.applies_if),
    rule, ruleRaw: row.numeric_rule || null, derived, formula: isEmpty(row.formula) ? null : row.formula,
    personnel: asArray(row.personnel).filter((p) => p && typeof p === 'object'),
    equipment: asArray(row.equipment).filter((p) => p && typeof p === 'object'),
    certifications: asArray(row.certifications).filter((p) => p && typeof p === 'object'),
    parts: partsAll, partsActive, partsSuperseded,
    updation: str(row.updation_rule), counting: str(row.counting_rules),
    figures: rule || derived.length ? [] : figuresIn(split.current || row.requirement),
    quote: str(row.source_quote), quoteByModel: str(row.quote_by_model), clauseText: str(row.clause_text),
    refs: rowRefs(row, ctx.defaultFile), evidenceStatus: str(row.evidence_status),
    verification: str(row.verification_status), pageCitedByModel: str(row.page_cited_by_model),
    confidence: confidenceOf(row), harvested: Boolean(row.harvested), keywords: asArray(row.search_keywords).map(str),
    subject: subjectId, extra: extra(row, PQ_SHOWN),
    search: [row.id, row.rfp_sl_no, row.title, row.requirement, row.evidence_required, row.category, row.source_quote]
      .map(str).join(' ').toLowerCase(),
  }
}

function tqDetail(row, ctx) {
  return {
    description: str(row.description), evidence: str(row.evidence_required), mode: str(row.evaluation_mode),
    slabs: asArray(row.slabs).filter((s) => s && typeof s === 'object'),
    perUnit: num(row.marks_per_unit) !== null ? { marks: num(row.marks_per_unit), unit: str(row.unit), cap: num(row.cap) } : null,
    quote: str(row.source_quote), quoteByModel: str(row.quote_by_model), clauseText: str(row.clause_text),
    refs: rowRefs(row, ctx.defaultFile), evidenceStatus: str(row.evidence_status), verification: str(row.verification_status),
    confidence: confidenceOf(row), amendmentText: str(row.amendment_text), requirementBefore: str(row.requirement_before),
    amendedBy: str(row.amended_by), subject: ctx.am.byRow[row.id] || null, keywords: asArray(row.search_keywords).map(str),
    pageCitedByModel: str(row.page_cited_by_model), extra: extra(row, TQ_SHOWN),
  }
}

function roleKey(s) {
  return str(s).toLowerCase().replace(/\(.*?\)/g, ' ').replace(/[^a-z]+/g, ' ').trim()
}

function keyPersonnel(tree, pqRows) {
  const out = []
  walk(tree, (n, depth, parent) => {
    if (n.children.length || !n.row) return
    const mode = str(n.row.evaluation_mode)
    const isPerson = mode === 'cv_rubric' || /key (personnel|expert|staff)|curriculum|\bcv\b/i.test(`${n.row.title} ${parent?.title || ''}`)
    if (!isPerson) return
    out.push({ key: n.key, id: n.id, serial: n.serial, role: n.title, group: parent && parent.kind === 'group' ? parent.title : '',
      marks: n.effective, stated: n.stated, description: str(n.row.description), evidence: str(n.row.evidence_required),
      slabs: asArray(n.row.slabs), confidence: confidenceOf(n.row), required: [] })
  })
  const unmatched = []
  for (const r of pqRows) {
    for (const p of r.personnel) {
      const want = roleKey(p.role)
      const hit = want && out.find((k) => {
        const have = roleKey(k.role)
        return have && (have.includes(want) || want.includes(have))
      })
      const entry = { ...p, rowId: r.id, stage: r.stage }
      if (hit) hit.required.push(entry)
      else unmatched.push(entry)
    }
  }
  return { roles: out, unmatched }
}

const DATE_FIELDS = [
  ['final_submission_date', 'Bid submission deadline', 'original_submission_date'],
  ['final_bid_open_date', 'Bid opening', 'original_bid_open_date'],
  ['clarification_deadline', 'Clarification deadline'],
]

const FEE_FIELDS = ['emd_amount', 'tender_fee', 'tender_processing_fee', 'bid_validity_days', 'performance_security', 'estimated_value']

function fieldConf(rubric, key) {
  const c = asObject(asObject(rubric.field_confidence)[key])
  return c.status ? { status: c.status, reasons: asArray(c.reasons).map(str) } : null
}

function fieldSource(meta, key) {
  const fs = asArray(asObject(meta.field_sources)[key]).filter((x) => x && typeof x === 'object')
  return fs.map((x) => ({ file: x.file || null, page: Number(String(x.page || '').replace(/\D+/g, '')) || null,
    quote: str(x.quote), value: x.value, label: `${x.file || ''} ${x.page || ''}`.trim() }))
}

function fact(rubric, meta, key, label, am, extraProps = {}) {
  const value = meta[key]
  if (isEmpty(value)) return null
  return { key, label: label || humanize(key), value, hint: typeof value === 'string' ? amountHint(value) : '',
    confidence: fieldConf(rubric, key), sources: fieldSource(meta, key), subject: am.byMeta[key] || null,
    evidence: str(asObject(asObject(rubric.validation).meta_evidence)[key]), ...extraProps }
}

/**
 * Bid opening vs submission deadline. The opening in force is final_bid_open_date, else original_bid_open_date.
 * Flags (a) a deadline that the amendments moved while the opening date was not revised and is now on or before the new
 * deadline, and (b) any opening strictly before the deadline. Compares day + time when both have a time, else the day.
 */
export function openingDateCheck(tenderMeta) {
  const meta = asObject(tenderMeta)
  const s = (v) => (typeof v === 'string' && v.trim() ? v.trim() : null)
  const finalOpen = s(meta.final_bid_open_date)
  const origOpen = s(meta.original_bid_open_date)
  const finalSub = s(meta.final_submission_date)
  const origSub = s(meta.original_submission_date)
  const effective = finalOpen || origOpen
  if (!effective) return null
  const notRevised = Boolean(origOpen) && (!finalOpen || finalOpen === origOpen || compareMoments(finalOpen, origOpen) === 0)
  const base = { effective, isOriginal: notRevised, flag: false, note: null }
  if (!finalSub) return base
  const cmp = compareMoments(effective, finalSub)
  if (cmp === null) return base
  const subAmended = Boolean(origSub) && origSub !== finalSub && compareMoments(origSub, finalSub) !== 0
  if (subAmended && notRevised && cmp <= 0) {
    return { ...base, flag: true, reason: 'deadline_moved',
      note: `Not revised by the amendments. The deadline moved to ${finalSub}, but no new opening date was issued. Verify the opening date on the portal or with the authority.` }
  }
  if (cmp < 0) {
    return { ...base, flag: true, reason: 'before_deadline',
      note: `This opening date is before the submission deadline (${finalSub}). Verify the opening date on the portal or with the authority.` }
  }
  return base
}

export function buildView(rubric, job = null) {
  const r = asObject(rubric)
  const meta = asObject(r.tender_meta)
  const method = asObject(r.evaluation_method)
  const validation = asObject(r.validation)
  const extraction = asObject(r.extraction)
  const conf = asObject(r.confidence_summary)
  const am = buildAmendments(r)
  const docs = buildDocCodes(r, am.docs)
  const ctx = { am, docs, defaultFile: defaultFile(meta) }

  // eligibility and other conditions
  const pq = asArray(r.pq_criteria).filter((x) => x && typeof x === 'object').map((row, i) => pqRow(row, i, ctx))
  const stageCounts = Object.fromEntries(STAGES.map((s) => [s.key, 0]))
  for (const row of pq) stageCounts[row.stage] = (stageCounts[row.stage] || 0) + 1
  const groupCounts = Object.fromEntries(CATEGORY_GROUPS.map((g) => [g.key, 0]))
  for (const row of pq) groupCounts[row.group] += 1

  // technical
  const tqRaw = asArray(r.tq_criteria).filter((x) => x && typeof x === 'object')
  const tree = buildTree(tqRaw)
  walk(tree, (n) => { if (n.row) n.detail = tqDetail(n.row, ctx) })
  const totals = summarise(tree, method.total_technical_marks)
  const personnel = keyPersonnel(tree, pq)

  // dates, fees, submission
  const dates = []
  for (const [key, label, originalKey] of DATE_FIELDS) {
    const f = fact(r, meta, key, label, am)
    const original = originalKey ? meta[originalKey] : null
    if (!f && isEmpty(original)) continue
    const amended = !isEmpty(original) && f && !(sameDate(original, f.value) || str(original) === str(f.value))
    dates.push({ ...(f || { key, label, value: null, confidence: null, sources: [], subject: am.byMeta[key] || null }),
      original: isEmpty(original) ? null : original, originalKey, amended,
      subject: (f && f.subject) || am.byMeta[key] || (originalKey && am.byMeta[originalKey]) || null })
  }
  const open = dates.find((d) => d.key === 'final_bid_open_date')
  const opening = openingDateCheck(meta)
  if (open && opening) {
    if (opening.isOriginal) open.display = `${opening.effective} (original date)`
    if (opening.flag) open.verifyNote = opening.note
  }
  const prebid = asObject(meta.pre_bid_meeting)
  if (!isEmpty(meta.pre_bid_meeting)) {
    dates.push({ key: 'pre_bid_meeting', label: 'Pre-bid meeting', value: typeof meta.pre_bid_meeting === 'string' ? meta.pre_bid_meeting : str(prebid.date) || null,
      detail: typeof meta.pre_bid_meeting === 'object' ? prebid : null, confidence: fieldConf(r, 'pre_bid_meeting'),
      sources: fieldSource(meta, 'pre_bid_meeting'), subject: am.byMeta.pre_bid_meeting || null })
  }
  for (const [key, label] of [['site_visit', 'Site visit'], ['hard_copy_submission', 'Hard-copy submission']]) {
    const o = asObject(meta[key])
    if (!isEmpty(o.deadline)) dates.push({ key, label: `${label} deadline`, value: str(o.deadline), detail: o, confidence: fieldConf(r, key), sources: [], subject: null })
  }
  // dated changes that set something other than the tender's own dates (e.g. a hard-copy EMD deadline)
  const otherDated = am.subjects.filter((s) => s.kind === 'date' && !['submission', 'opening'].includes(s.dateKind))
  const timeline = dates.map((d) => (dateKey(str(d.value)) !== null
    ? { key: d.key, label: d.label, value: d.value, day: dateKey(str(d.value)), amended: d.amended, subject: d.subject }
    : dateKey(str(d.original)) !== null ? { key: d.key, label: `${d.label} (original date)`, value: d.original, day: dateKey(str(d.original)), amended: false, subject: d.subject } : null))
    .filter(Boolean)
  for (const s of otherDated) {
    const day = dateKey(s.current)
    if (day !== null) timeline.push({ key: s.id, label: s.title, value: s.current, day, amended: true, subject: s.id })
  }
  timeline.sort((a, b) => a.day - b.day)

  const fees = FEE_FIELDS.map((k) => fact(r, meta, k, null, am, k === 'bid_validity_days' && num(meta[k]) !== null ? { display: `${meta[k]} days` } : {})).filter(Boolean)
  if (isEmpty(meta.tender_processing_fee) && !isEmpty(meta.processing_fee)) fees.splice(2, 0, fact(r, meta, 'processing_fee', 'Processing fee', am))
  for (const f of asArray(meta.other_fees).filter((x) => x && typeof x === 'object')) {
    fees.push({ key: `other:${f.name}`, label: str(f.name) || 'Other fee', value: f.amount, hint: amountHint(str(f.amount)),
      confidence: null, sources: f.page ? [{ file: ctx.defaultFile, page: Number(String(f.page).replace(/\D+/g, '')) || null, quote: '', label: str(f.page) }] : [], subject: null })
  }
  const tfee = fees.find((f) => f.key === 'tender_fee')
  const pfee = fees.find((f) => f.key === 'tender_processing_fee' || f.key === 'processing_fee')
  if (tfee && pfee && str(tfee.value).trim() === str(pfee.value).trim()) {
    const sameSource = !pfee.sources.length || (tfee.sources.length > 0
      && pfee.sources.every((ps) => tfee.sources.some((ts) => ts.file === ps.file && ts.page === ps.page)))
    if (sameSource) {
      pfee.possibleDuplicate = true
      pfee.note = 'Same amount as the tender fee, with no separate source for a processing fee. Confirm whether a separate processing fee applies.'
    }
  }
  const securities = ['bid_security', 'mse_startup_relaxations'].map((k) => fact(r, meta, k, null, am)).filter(Boolean)
  const submission = ['submission_mode', 'submission_channel', 'hard_copy_submission', 'site_visit', 'consortium_jv_allowed',
    'consortium_allowed', 'competition_scope'].map((k) => fact(r, meta, k, null, am)).filter(Boolean)
    .filter((f) => !(f.key === 'consortium_allowed' && !isEmpty(meta.consortium_jv_allowed)))

  // overview facts
  const profile = ['reference_no', 'authority', 'location', 'work_location', 'estimated_value', 'contract_duration',
    'contract_rate_type', 'construction_period', 'defects_liability_period', 'contract_extension_option', 'package_id']
    .map((k) => fact(r, meta, k, null, am, ['location', 'work_location'].includes(k) ? { display: locationText(meta[k]) } : {}))
    .filter(Boolean)
  const shownMeta = new Set(['title', 'executive_brief', 'scope_summary', 'domain_keywords', 'brief', 'field_sources',
    'base_rfp_files', 'corrigendum_files', 'original_submission_date', 'original_bid_open_date', 'processing_fee', 'lots',
    'other_fees', 'pre_bid_meeting', 'extraction_warning', ...DATE_FIELDS.map((d) => d[0]), ...FEE_FIELDS,
    ...profile.map((f) => f.key), ...securities.map((f) => f.key), ...submission.map((f) => f.key), 'consortium_allowed',
    'final_submission_date_by_model', 'consortium_allowed_by_model'])
  const otherMeta = Object.entries(meta).filter(([k, v]) => !shownMeta.has(k) && !isEmpty(v))

  const methodShown = new Set(['type', 'technical_weight', 'commercial_weight', 'min_technical_score', 'total_technical_marks',
    'normalize_technical', 'commercial_formula', 'price_basis', 'summary_rule', 'envelopes', 'stages', 'category_minimums',
    'cleared_by_validation'])
  const methodOther = Object.entries(method).filter(([k, v]) => !methodShown.has(k) && !isEmpty(v))
  const contract = Object.entries(asObject(r.contract_terms)).filter(([, v]) => !isEmpty(v))

  // review
  const tqById = {}
  walk(tree, (n) => { if (n.id && n.row) tqById[n.id] = n })
  const items = asArray(conf.review_items).filter((x) => x && typeof x === 'object').map((it, i) => {
    const item = str(it.item)
    const section = str(it.section).trim().toLowerCase().replace(/[\s-]+/g, '_')
    let target = null
    let displayTitle = item
    let refs = parseRef(it.page, ctx.defaultFile)
    if (section === 'eligibility') {
      const row = pq.find((p) => p.id === item)
      if (row) {
        target = { section: 'eligibility', focus: item }
        displayTitle = row.title || row.currentRequirement.slice(0, 80) || item
        if (row.refs.length) refs = row.refs
      }
    } else if (section === 'technical') {
      target = { section: 'technical', focus: item === 'section total' ? 'total' : item }
      const node = tqById[item]
      if (node) {
        displayTitle = `${node.serial ? `${node.serial} · ` : ''}${node.title}`
        if (node.detail?.refs?.length) refs = node.detail.refs
      } else if (item === 'section total') {
        displayTitle = 'Technical marks total'
      }
    } else if (section === 'amendments') {
      const [file, ...rest] = item.split(': ')
      const clause = rest.join(': ')
      const ch = am.changes.find((c) => c.file === file && c.clause === clause) || am.changes.find((c) => item.includes(c.clause) && c.clause)
      target = ch ? { section: 'amendments', focus: ch.subject } : { section: 'amendments' }
      const subj = ch ? am.subjects.find((s) => s.id === ch.subject) : null
      const code = file ? (docs.codeOf(file) || file) : ''
      displayTitle = subj ? `${subj.title}${code ? ` (${code})` : ''}` : (clause ? `${clause}${code ? ` (${code})` : ''}` : item)
      if (ch?.file) {
        const pageNum = ch.page ? Number(String(ch.page).replace(/\D+/g, '')) || null : null
        refs = [{ file: ch.file, page: pageNum, label: `${ch.file}${ch.page ? ` ${ch.page}` : ''}`, quote: ch.after }]
      }
    } else if (section === 'tender_details') {
      const isDateOrFee = ['final_submission_date', 'original_submission_date', 'final_bid_open_date', 'original_bid_open_date', 'tender_fee', 'emd_amount', 'tender_processing_fee', 'processing_fee', 'bid_validity_days', 'performance_security', 'site_visit', 'hard_copy_submission', 'pre_bid_meeting', 'clarification_deadline', 'submission_mode', 'submission_channel', 'bid_security', 'mse_startup_relaxations'].includes(item)
      target = { section: isDateOrFee ? 'dates' : 'overview', focus: item }
      displayTitle = humanize(item)
      const fs = fieldSource(meta, item)
      if (fs.length) refs = fs
    } else if (section === 'evaluation_method') {
      target = { section: 'overview', focus: item }
      displayTitle = humanize(item)
    }
    return { key: `rv-${i}`, section, item, title: displayTitle, reasons: asArray(it.reasons).map(str), page: str(it.page),
      refs, values: asObject(it.values), target }
  })
  const sectionConf = Object.fromEntries(['eligibility', 'technical', 'amendments', 'tender_details', 'evaluation_method']
    .map((k) => [k, { verified: num(asObject(conf[k]).verified) ?? 0, review: num(asObject(conf[k]).review) ?? 0 }]))
  const warnings = asArray(validation.warnings).filter((w) => w && typeof w === 'object')
  const warningGroups = {}
  for (const w of warnings) (warningGroups[str(w.check) || 'other'] ||= []).push(w)
  const gaps = Object.entries(asObject(validation.gaps)).flatMap(([section, list]) => asArray(list).map((g) => ({ section, text: str(g) })))

  const reviewCount = items.length
  const baseFiles = asArray(meta.base_rfp_files).map(str).filter(Boolean)
  const complete = job ? job.status === 'complete' : !validation.completeness_problem
  const brief = asObject(meta.brief)

  const title = str(meta.title) || str(job?.files?.find((f) => f.role === 'rfp')?.name) || 'Untitled tender'
  return {
    shortTitle: shortTitle(title), docs,
    title: str(meta.title) || str(job?.files?.find((f) => f.role === 'rfp')?.name) || 'Untitled tender',
    meta, method, complete, completenessProblem: str(validation.completeness_problem || job?.completeness_problem),
    extractionWarning: str(meta.extraction_warning),
    overview: {
      authority: str(meta.authority), reference: str(meta.reference_no), location: locationText(meta.location),
      summary: str(meta.executive_brief || brief.summary), scope: str(meta.scope_summary),
      keywords: asArray(meta.domain_keywords).map(str).filter(Boolean), profile, otherMeta,
      deadlineHistory: str(brief.deadline_history),
      methodLine: [str(method.type), num(method.technical_weight) !== null && num(method.commercial_weight) !== null
        ? `${Math.round(num(method.technical_weight) * 100)}:${Math.round(num(method.commercial_weight) * 100)}` : ''].filter(Boolean).join(' '),
      methodOther, lots: asArray(meta.lots).filter((l) => l && typeof l === 'object'),
    },
    documents: { base: baseFiles, amendments: am.docs, extractionFiles: asArray(extraction.files) },
    dates, timeline, fees, securities, submission, otherDated,
    eligibility: { rows: pq, stageCounts, groupCounts, total: pq.length },
    technical: { tree, totals, personnel, rows: tqRaw.length, categoryMinimums: asArray(method.category_minimums),
      qualitative: asArray(method.qualitative_criteria) },
    amendments: am,
    contract, methodOther,
    review: { items, count: reviewCount, sectionConf, total: { verified: num(asObject(conf.total).verified) ?? 0, review: num(asObject(conf.total).review) ?? 0 },
      topReasons: asArray(conf.top_reasons), ambiguities: asArray(r.ambiguities).filter((a) => a && typeof a === 'object'),
      warnings, warningGroups, gaps, notes: asArray(r.normalisation_notes).map(str).filter(Boolean),
      droppedRows: asArray(validation.dropped_rows), nulled: asObject(validation.nulled_fields),
      corrections: asObject(validation.corrections), counts: asObject(validation.counts),
      cleared: method.cleared_by_validation || null },
    extraction,
  }
}

/** Items the completeness check expects to see rendered, by kind. */
export function expectedItems(rubric) {
  const r = asObject(rubric)
  const tq = asArray(r.tq_criteria).filter((x) => x && typeof x === 'object')
  return {
    pq: asArray(r.pq_criteria).filter((x) => x && typeof x === 'object').map((x, i) => str(x.id || `PQ row ${i + 1}`)),
    tq: tq.map((x, i) => str(x.id ?? `row ${i + 1}`)),
    tqWithMarks: tq.filter((x) => (num(x.max_marks) || 0) > 0 || (num(x.group_max) || 0) > 0).map((x, i) => str(x.id ?? `row ${i + 1}`)),
    changes: asArray(r.corrigenda_changes).filter((x) => x && typeof x === 'object').map((_, i) => `chg-${i}`),
    ambiguities: asArray(r.ambiguities).length,
    reviewItems: asArray(asObject(r.confidence_summary).review_items).length,
  }
}

const LEAD = /^\s*(?:request\s+for\s+proposals?|request\s+for\s+qualification|rfp|rfq|e-?tender|tender|notice\s+inviting\s+(?:e-?)?tenders?|nit|bid\s+document|expression\s+of\s+interest|eoi|selection\s+of|appointment\s+of|empanelment\s+of|engagement\s+of|hiring\s+of)\s*(?:\((?:rfp|rfq|eoi|nit)\))?\s*(?:for|of|:|-|–)?\s*/i

/** A readable short name for headers and lists (the full title stays in the hero and in tooltips). */
export function shortTitle(title, max = 72) {
  let t = str(title).replace(/\s+/g, ' ').trim()
  for (let i = 0; i < 3; i += 1) {
    const next = t.replace(LEAD, '')
    if (next === t || next.length < 12) break
    t = next
  }
  t = t.charAt(0).toUpperCase() + t.slice(1)
  if (t.length <= max) return t
  const acronym = (t.match(/\(([A-Z][A-Za-z0-9&.-]{1,14})\)\s*$/) || [])[1]
  const room = acronym ? max - acronym.length - 4 : max - 1
  const cut = t.slice(0, room).replace(/\s+\S*$/, '')
  return acronym ? `${cut}… (${acronym})` : `${cut}…`
}
