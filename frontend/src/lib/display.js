// Display text written by LLMThing (backend/app/present → display.json next to rubric.json, served at
// GET /api/jobs/{id}/display). Every accessor falls back to deterministic text built from the rubric, so the UI
// works without display.json (not generated yet, stale, or a field the number guard rejected).
//
// display.json (version 1):
// {
//   version: 1, job_id, model, generated_at, source_hash, stale?: bool,
//   tender:      { title_short, authority_short },
//   pq:          { [rowKey]: { headline, value_short, summary } },     rowKey = row id, else "#<index>"
//   tq:          { [rowKey]: { headline, value_short, summary } },
//   changes:     { [changeIdx]: { what_changed } },                   index into rubric.corrigenda_changes
//   ambiguities: { [ambIdx]: { one_liner } },                         index into rubric.ambiguities
//   facts:       { [tender_meta key]: { value_short } },
//   fallback:    [{ section, key, field, reason }],                    fields the guard rejected (value is null)
//   stats:       { fields, generated, fallback }
// }
// A field that is missing, null or empty means "use the deterministic text".
import { asObject, fmtNum, isEmpty, lakhCrore, str } from './format.js'

const UNIT_WORDS = { INR_Cr: 'crore', INR_cr: 'crore', INR_Lakh: 'lakh', INR_lakh: 'lakh', INR_L: 'lakh', INR_Crore: 'crore' }

const clean = (v) => (typeof v === 'string' && v.trim() ? v.trim() : '')

/** Normalise the fetched payload; returns null when absent or stale (rubric changed since it was written). */
export function normaliseDisplay(raw) {
  const d = asObject(raw)
  if (!d.version || d.stale) return null
  return {
    model: str(d.model), generatedAt: str(d.generated_at),
    tender: asObject(d.tender), pq: asObject(d.pq), tq: asObject(d.tq), changes: asObject(d.changes),
    ambiguities: asObject(d.ambiguities), facts: asObject(d.facts),
  }
}

/** Fetch display text for a job; resolves to null on 404 / error (the UI then uses deterministic text). */
export async function fetchDisplay(jobId) {
  if (!jobId) return null
  try {
    const r = await fetch(`/api/jobs/${jobId}/display`)
    if (!r.ok) return null
    return normaliseDisplay(await r.json())
  } catch {
    return null
  }
}

const rowKey = (row) => (row?.id ? String(row.id) : `#${row?.index ?? ''}`)

/** Deterministic short value for a numeric rule: the key figure only, no year lists ("≥ ₹20 crore", "≥ 8 years"). */
export function shortRule(rule) {
  const r = asObject(rule)
  const amount = (v, unit) => {
    if (isEmpty(v)) return ''
    if (unit && UNIT_WORDS[unit]) return `₹${fmtNum(v)} ${UNIT_WORDS[unit]}`
    if (unit === 'INR' || unit === 'Rs' || unit === '₹') return lakhCrore(v) || `₹${fmtNum(v)}`
    if (unit && /percent|%/i.test(unit)) {
      const of = String(unit).replace(/_/g, ' ').replace(/^.*?(percent|%)\s*/i, '').trim()
      return `${fmtNum(v)}%${of ? ` ${of}` : ''}`
    }
    return `${fmtNum(v)}${unit ? ` ${String(unit).replace(/_/g, ' ').replace(/\bcount\b/, '').trim()}` : ''}`.trim()
  }
  if (!isEmpty(r.min_value)) return `≥ ${amount(r.min_value, r.unit)}`
  if (!isEmpty(r.max_value)) return `≤ ${amount(r.max_value, r.unit)}`
  if (!isEmpty(r.value_abs)) return amount(r.value_abs, r.unit)
  return ''
}

/**
 * Eligibility / conditions row text: { headline, valueShort, summary, generated }.
 * Fallback: headline = row title; valueShort = shortRule(numeric_rule); summary = '' (the full text stays on expand).
 */
export function pqText(display, row) {
  const d = asObject(display?.pq?.[rowKey(row)])
  const valueShort = clean(d.value_short) || shortRule(row?.ruleRaw)
  const headline = clean(d.headline) || str(row?.title) || str(row?.currentRequirement).slice(0, 80)
  return { headline, valueShort, summary: clean(d.summary), generated: Boolean(clean(d.headline)) }
}

/** Technical row text: { headline, valueShort, summary, generated }; fallback headline = node title. */
export function tqText(display, node) {
  const d = asObject(display?.tq?.[node?.id ? String(node.id) : ''])
  return { headline: clean(d.headline) || str(node?.title), valueShort: clean(d.value_short), summary: clean(d.summary),
    generated: Boolean(clean(d.headline)) }
}

/** One line for an amendment change; fallback: "<clause>: <before> → <after>" shortened. */
export function changeLine(display, change) {
  const d = asObject(display?.changes?.[String(change?.idx)])
  if (clean(d.what_changed)) return clean(d.what_changed)
  const short = (t) => { const s = str(t).replace(/\s+/g, ' ').trim(); return s.length > 60 ? `${s.slice(0, 57)}…` : s }
  const before = short(change?.before)
  const after = short(change?.after)
  return before && after ? `${before} → ${after}` : after || before || str(change?.clause)
}

/** One line for an ambiguity (unclear / conflicting clause); fallback: the issue text. */
export function ambiguityLine(display, ambIndex, amb) {
  const d = asObject(display?.ambiguities?.[String(ambIndex)])
  return clean(d.one_liner) || str(amb?.issue)
}

/** Short form of a tender_meta fact for Key details; fallback: the value as extracted. */
export function factShort(display, key, value) {
  const d = asObject(display?.facts?.[key])
  return clean(d.value_short) || (typeof value === 'string' ? value : '')
}

/** Short tender title / authority for cards and lists; fallback: the full text. */
export function tenderShort(display, title, authority) {
  const t = asObject(display?.tender)
  return { title: clean(t.title_short) || str(title), authority: clean(t.authority_short) || str(authority) }
}
