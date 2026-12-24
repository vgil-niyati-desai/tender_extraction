// Evidence check: "does VGIL meet this criterion, and what proves it?" (backend/app/evidence_check.py).
// Everything here is a SUGGESTION. It never reads or writes the team's own marking (desk.js), and never feeds the
// qualify counts or the bid / no-bid decision.
import { useCallback, useEffect, useRef, useState } from 'react'
import { asArray, asObject, str } from './format.js'

/** How each suggested verdict reads on screen. "Unable to Verify" means no proof found yet, not a failure. */
export const SUGGESTION = {
  Meets: { label: 'Meets', tone: 'ok', short: 'Meets' },
  'Partially Meets': { label: 'Partly meets', tone: 'warn', short: 'Partly meets' },
  'Does Not Meet': { label: 'Does not meet', tone: 'bad', short: 'Does not meet' },
  'Unable to Verify': { label: 'No proof found yet', tone: 'muted', short: 'No proof yet' },
  declaration: { label: 'You declare this', tone: 'info', short: 'You declare this' },
  person: { label: 'A person decides', tone: 'warn', short: 'A person decides' },
  error: { label: 'Could not be checked', tone: 'muted', short: 'Not checked' },
  changed: { label: 'Tender changed, check again', tone: 'muted', short: 'Check again' },
  unchecked: { label: 'Not checked: confirm this yourself', tone: 'warn', short: 'Not checked: confirm this yourself' },
}

/** The suggestion meta for one criterion result (declarations and errors first). */
export function suggestionOf(c) {
  if (!c) return null
  if (c.error) return SUGGESTION.error
  if (c.basis === 'declaration') return SUGGESTION.declaration
  if (c.personDecides) return SUGGESTION.person
  return SUGGESTION[c.verdict] || SUGGESTION['Unable to Verify']
}

/** A result needs a person's attention: Does Not Meet, or the engine flagged it for review. */
export function needsCheck(c) {
  return Boolean(c && !c.error && (c.verdict === 'Does Not Meet' || c.needs_review || (c.similarWork && c.basis !== 'declaration')))
}

/** One "Check this" message per requirement: does-not-meet warning, the engine's review reasons, similar-work cue. */
export function checkCue(c, reasons = []) {
  if (!needsCheck(c)) return ''
  const bits = []
  if (c.verdict === 'Does Not Meet') bits.push('The documents suggest VGIL does not meet this. Read the proof before deciding.')
  if (c.similarWork && c.basis !== 'declaration') {
    bits.push(c.verdict === 'Unable to Verify' || !c.evidence?.length
      ? 'Suitable projects can be missed. Look for a matching project before you decide.'
      : 'Similar work is judged automatically and can be wrong. Read the proof and confirm the project really matches before you mark it.')
  }
  bits.push(...reasons)
  return bits.filter((t, i, a) => t && a.indexOf(t) === i).join(' ')
}

/** The one PMS address. "View document" opens the original there, with the person's own PMS sign-in (never proxied). */
export const PMS_BASE = 'https://pms.vgilinfra.com'
const PMS_DOC_ID = /^[0-9a-f]{24}$/

/** Link to a company document in PMS (PDFs open at the cited page); null without a valid document id. */
export function pmsDocLink(docId, file, page) {
  const id = str(docId)
  if (!PMS_DOC_ID.test(id)) return null
  const pdfPage = /\.pdf$/i.test(str(file)) && Number(page) > 0 ? `#page=${Number(page)}` : ''
  return `${PMS_BASE}/api/documents/${id}/file?disposition=inline${pdfPage}`
}

/** "Tax - GST.pdf" -> "Tax - GST"; "CA_Certificate_FY24-25.pdf" -> "CA Certificate FY24-25". */
export function readableFile(name) {
  const s = str(name).trim()
  if (!s) return 'Company document'
  return s.replace(/\.(pdf|docx?|xlsx?|jpe?g|png|tiff?)$/i, '').replace(/[_]+/g, ' ').replace(/\s{2,}/g, ' ').trim() || s
}

/** The engine joins part results as "[Part] Verdict: text"; on screen the verdict is already shown, so drop the tags. */
export function cleanExplanation(text) {
  return str(text)
    .replace(/\[[^\]]{1,600}\]\s*(?:Meets|Partially Meets|Does Not Meet|Unable to Verify)\s*:\s*/g, '')
    .replace(/^(?:Meets|Partially Meets|Does Not Meet|Unable to Verify)\s*:\s*/, '')
    .replace(/\s{2,}/g, ' ').trim()
}

const IN2 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })
const crore = (rupees) => `₹${IN2.format(Math.round((rupees / 1e7) * 100) / 100)} crore`

/**
 * Readable engine wording (display only; quotes are never passed through this):
 * amounts of 100 lakh or more in crore, ">=" as "at least", "<" as "below", engine notes like
 * "('as on 31st March 2026' in the requirement)" dropped, sentences start with a capital.
 */
export function readable(text) {
  let t = str(text)
  if (!t) return ''
  // drop engine notes: innermost "( … in the requirement)" first, then any parentheses left empty
  for (let i = 0; i < 3; i += 1) t = t.replace(/\s*\((?:[^()]*?)\bin the requirement\b(?:[^()]*?)\)/gi, '')
  t = t.replace(/\(\s*\)/g, '')
  // ₹12,122.13 lakh -> ₹121.22 crore (only from 100 lakh up)
  t = t.replace(/₹\s?(\d[\d,]*(?:\.\d+)?)\s*lakhs?\b/gi, (m, n) => {
    const lakh = Number(n.replace(/,/g, ''))
    return Number.isFinite(lakh) && lakh >= 100 ? crore(lakh * 1e5) : m
  })
  // plain rupees ₹1,201,435,081 or ₹1,20,14,35,081 -> ₹120.14 crore (from ₹1 crore up)
  t = t.replace(/₹\s?(\d{1,3}(?:,\d{2,3})+|\d{8,})(\.\d+)?(?!\s*(?:lakh|crore|cr\b|%|\d))/gi, (m, n, dec) => {
    const rupees = Number(`${n.replace(/,/g, '')}${dec || ''}`)
    return Number.isFinite(rupees) && rupees >= 1e7 ? crore(rupees) : m
  })
  t = t.replace(/\s*(?:>=|≥)\s*/g, ' at least ').replace(/\s*(?:<=|≤)\s*/g, ' at most ')
    .replace(/\s+<\s*(?=[₹\d])/g, ' below ').replace(/\s+>\s*(?=[₹\d])/g, ' above ')
  t = t.replace(/\s{2,}/g, ' ').replace(/\s+([,.;:)])/g, '$1').replace(/\(\s+/g, '(').trim()
  t = t.replace(/(^|[.!?]\s+)([a-z])/g, (m, pre, ch) => pre + ch.toUpperCase())
  return t
}

/** "2026-08-07" -> "7 Aug 2026"; anything else unchanged. */
export function readableDate(value) {
  const m = str(value).match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (!m) return str(value)
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  const mi = Number(m[2]) - 1
  return mi >= 0 && mi < 12 ? `${Number(m[3])} ${months[mi]} ${m[1]}` : str(value)
}

const squashText = (x) => str(x).toLowerCase().replace(/[^a-z0-9₹]+/g, '')

/** True when the fact line only restates the quote. */
export function factRepeatsQuote(fact, quote) {
  const f = squashText(fact)
  const q = squashText(quote)
  if (!f || (q && (q.includes(f) || f.includes(q)))) return true
  // "GST registration: constitution of business is Public Limited Company" restates its quote plus a label
  const words = (x) => str(x).toLowerCase().split(/[^a-z0-9₹]+/).filter(Boolean)
  const quoteWords = new Set(words(quote))
  const extra = words(fact).filter((w) => !quoteWords.has(w))
  return quoteWords.size > 0 && extra.length <= 3 && words(fact).length - extra.length >= 3
}

/** Proof grouped by document and page: one heading, then its quotes. */
export function groupProof(evidence) {
  const groups = []
  const byKey = new Map()
  for (const e of evidence || []) {
    const key = `${e.file}|${e.page ?? ''}`
    let g = byKey.get(key)
    if (!g) {
      g = { key, file: e.file, type: e.type, page: e.page, date: readableDate(e.date), project: e.project, client: e.client, template: '', items: [], link: null }
      byKey.set(key, g)
      groups.push(g)
    }
    if (e.template === 'template') g.template = 'template'
    if (!g.link) g.link = pmsDocLink(e.docId, e.file, e.page)
    g.items.push({ id: e.id, quote: e.quote, fact: e.fact && !factRepeatsQuote(e.fact, e.quote) ? readable(e.fact) : '' })
  }
  return groups
}

// The gate's own sentence; when the row reads "A person decides" the screen says it once, in its own box.
const GATE_LINE = /A person decides: the app may not yet decide this kind of condition \(.*?\)\)?\.\s*/g
const withoutGateLine = (t) => str(t).replace(GATE_LINE, '').replace(/^\s*What was found:\s*/i, 'What was found: ').trim()

function normCriterion(raw) {
  const c0 = asObject(raw)
  const c = c0.person_decides
    ? { ...c0, explanation: withoutGateLine(c0.explanation), review_reasons: asArray(c0.review_reasons).map(withoutGateLine).filter(Boolean) }
    : c0
  const shown = Boolean(c.shown)
  const out = { link: str(c.link) || 'unchanged', shown }
  if (!shown) return out
  return {
    ...out,
    verdict: str(c.verdict),
    basis: str(c.basis),
    needs_review: Boolean(c.needs_review),
    // shown once, as the first line (notChecked), so neither the reasons nor the explanation repeat it
    notChecked: asArray(c.not_checked).map(str).filter(Boolean),
    notDone: asArray(c.not_done).map(str).filter(Boolean), // no answer to a question: technical, run again
    review_reasons: asArray(c.review_reasons).filter((r) => !/^not checked: /i.test(str(r)) || !asArray(c.not_checked).length)
      .filter((r) => !/^(check not done|the check could not be done)/i.test(str(r)) || !asArray(c.not_done).length).map(readable).filter(Boolean),
    explanation: readable(cleanExplanation(str(c.explanation).replace(/^(?:Not (?:checked|shown): |The check could not be done)[^\n]*\n/, ''))),
    parts: asArray(c.parts).filter((p) => p && typeof p === 'object').map((p) => ({
      part: readable(p.part), verdict: str(p.verdict), explanation: readable(cleanExplanation(p.explanation)),
      gaps: asArray(p.gaps).map(readable).filter(Boolean), fixable: asArray(p.fixable).map(readable).filter(Boolean),
      needs_review: asArray(p.needs_review).map(readable).filter(Boolean), evidence_ids: asArray(p.evidence_ids).map(str),
      actions: asArray(p.actions).map(readable).filter(Boolean), unchecked: str(p.unchecked_condition),
    })),
    evidence: asArray(c.evidence).filter((e) => e && typeof e === 'object').map((e) => ({
      id: str(e.id), file: str(e.file_name), type: str(e.document_type), date: str(e.document_date), docId: str(e.pms_doc_id),
      project: str(e.project_title), client: str(e.client), page: e.page ?? null, quote: str(e.quote),
      fact: str(e.fact), template: str(e.template_level),
    })),
    gaps: asArray(c.gaps).map(readable).filter(Boolean),
    fixable: asArray(c.fixable).map(readable).filter(Boolean),
    actions: asArray(c.actions).map(readable).filter(Boolean),
    error: Boolean(c.error),
    similarWork: Boolean(c.similar_work),
    // the app may not decide this kind of condition yet: the documents are shown, a person decides
    personDecides: Boolean(c.person_decides),
    readNote: str(c.read_note), // the job has an extraction warning: the tender may not have been read completely
    kindsNotPassed: asArray(c.kinds_not_passed).map(str).filter(Boolean),
    hint: str(c.hint), // only when the gate's show_hints setting is on (off by default)
    alsoRead: asArray(c.also_read).filter((d) => d && typeof d === 'object').map((d) => `${readableFile(d.file_name)}${d.page ? `, page ${d.page}` : ''}: ${str(d.shows)}`),
  }
}

/** Normalise GET /evidence; unknown fields ignored, missing ones empty. */
export function normaliseEvidence(raw) {
  const d = asObject(raw)
  const r = d.result && typeof d.result === 'object' ? d.result : null
  const criteria = {}
  if (r) for (const [id, c] of Object.entries(asObject(r.criteria))) criteria[id] = normCriterion(c)
  return {
    state: ['never', 'running', 'done', 'failed', 'interrupted'].includes(d.state) ? d.state : 'never',
    extractionWarnings: asArray(d.extraction_warnings).map(str).filter(Boolean),
    busyOther: d.busy_other ? { title: str(d.busy_other.title) } : null,
    running: d.running ? { startedAt: str(d.running.started_at), by: str(d.running.by), elapsed: Number(d.running.elapsed_s) || 0 } : null,
    lastAttempt: d.last_attempt ? { status: str(d.last_attempt.status), message: str(d.last_attempt.message),
      finishedAt: str(d.last_attempt.finished_at), startedAt: str(d.last_attempt.started_at) } : null,
    result: r ? {
      checkedAt: str(r.checked_at), by: str(r.by),
      freshness: ['current', 'equivalent', 'outdated', 'unknown'].includes(r.freshness) ? r.freshness : 'unknown',
      counts: { meets: 0, partial: 0, not_met: 0, unverified: 0, declaration: 0, person: 0, ...asObject(r.counts) },
      criteria, newIds: asArray(r.new_ids).map(str),
    } : null,
  }
}

/** Load the evidence state for a job; poll while a check runs; start a check. */
export function useEvidence(jobId, { enabled = true, path = 'evidence', normalise = normaliseEvidence } = {}) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const timer = useRef(null)

  const load = useCallback(async () => {
    if (!jobId || !enabled) return null
    try {
      const r = await fetch(`/api/jobs/${jobId}/${path}`)
      if (!r.ok) return null
      const next = normalise(await r.json())
      setData(next)
      return next
    } catch {
      return null
    }
  }, [jobId, enabled, path, normalise])

  useEffect(() => {
    let live = true
    const tick = async () => {
      const next = await load()
      if (!live) return
      if (next && (next.state === 'running' || next.busyOther)) timer.current = window.setTimeout(tick, next.state === 'running' ? 5000 : 15000)
    }
    tick()
    return () => { live = false; window.clearTimeout(timer.current) }
  }, [load])

  const start = useCallback(async () => {
    setStarting(true)
    setError('')
    try {
      const r = await fetch(`/api/jobs/${jobId}/${path}/check`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      const body = await r.json().catch(() => ({}))
      if (!r.ok) setError(typeof body.detail === 'string' ? body.detail : 'The check could not start.')
      window.clearTimeout(timer.current)
      const poll = async () => {
        const next = await load()
        if (next?.state === 'running') timer.current = window.setTimeout(poll, 5000)
      }
      await poll()
    } finally {
      setStarting(false)
    }
  }, [jobId, load, path])

  return { data, error, starting, start, reload: load }
}

/** "14 min" / "45 s" for a running check. */
export function elapsedText(seconds) {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  return `${Math.round(s / 60)} min`
}
