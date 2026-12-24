// Technical evidence check: "which of these marks can VGIL's own documents earn?" (backend/app/technical_check.py).
// Everything here is a SUGGESTION, kept apart from the team's own scores ("Our score", desk.js): it never reads or writes them.
import { asArray, asObject, num, str } from './format.js'
import { readable, readableFile } from './evidence.js'

/** How a row's suggestion reads. A kind the app may not decide yet is "A person decides", never an answer. */
export const TECH_SUGGESTION = {
  Meets: { label: 'Full marks proven', tone: 'ok', short: 'Full marks proven' },
  'Partially Meets': { label: 'Some marks proven', tone: 'warn', short: 'Some marks proven' },
  'Does Not Meet': { label: 'Does not earn marks', tone: 'bad', short: 'No marks' },
  'Unable to Verify': { label: 'No proof found yet', tone: 'muted', short: 'No proof yet' },
  person: { label: 'A person decides', tone: 'warn', short: 'A person decides' },
  people: { label: 'For a person to score', tone: 'info', short: 'For a person to score' },
  error: { label: 'Could not be checked', tone: 'muted', short: 'Not checked' },
}

export function techSuggestionOf(r) {
  if (!r) return null
  if (r.error) return TECH_SUGGESTION.error
  if (!r.covered) return TECH_SUGGESTION.people
  if (r.personDecides) return TECH_SUGGESTION.person
  return TECH_SUGGESTION[r.verdict] || TECH_SUGGESTION['Unable to Verify']
}

const n = (x) => num(x)

function normRow(raw) {
  const r = asObject(raw)
  const shown = Boolean(r.shown)
  const out = { link: str(r.link) || 'unchanged', shown }
  if (!shown) return out
  return {
    ...out,
    id: str(r.id),
    error: Boolean(r.error),
    covered: Boolean(r.covered),
    verdict: str(r.verdict),
    personDecides: Boolean(r.person_decides),
    readNote: str(r.read_note),
    kindsNotPassed: asArray(r.kinds_not_passed).map(str).filter(Boolean),
    summary: readable(r.summary),
    maxMarks: n(r.max_marks),
    proven: n(r.proven_marks),
    possible: n(r.possible_marks),
    person: n(r.needs_person_marks),
    notAvailable: n(r.not_available_marks),
    calculated: Boolean(r.marks_calculated),
    personReason: readable(r.person_reason),
    step: readable(r.step),
    units: asArray(r.units).filter((u) => u && typeof u === 'object').map((u) => ({
      unit: str(u.unit), client: str(u.client), status: ['proven', 'possible'].includes(u.status) ? u.status : 'not_counted',
      why: asArray(u.why).map(readable).filter(Boolean), toGet: readable(u.to_get), evidenceIds: asArray(u.evidence_ids).map(str),
    })),
    evidence: asArray(r.evidence).filter((e) => e && typeof e === 'object').map((e) => ({
      id: str(e.id), file: str(e.file_name), type: str(e.document_type), date: '', docId: str(e.pms_doc_id),
      project: str(e.project_title), client: str(e.client), page: e.page ?? null, quote: str(e.quote), fact: str(e.fact), template: str(e.template_level),
    })),
    toGet: asArray(r.to_get).map(readable).filter(Boolean),
    toConfirm: asArray(r.to_confirm).map(readable).filter(Boolean),
    review: asArray(r.needs_review).map(readable).filter(Boolean),
    alsoRead: asArray(r.also_read).filter((d) => d && typeof d === 'object').map((d) => `${readableFile(d.file_name)}${d.page ? `, page ${d.page}` : ''}: ${str(d.shows)}`),
  }
}

/** Normalise GET /technical-evidence; unknown fields ignored, missing ones empty. */
export function normaliseTechnical(raw) {
  const d = asObject(raw)
  const r = d.result && typeof d.result === 'object' ? d.result : null
  const rows = {}
  if (r) for (const [id, row] of Object.entries(asObject(r.rows))) rows[id] = normRow(row)
  const t = asObject(r?.totals)
  return {
    state: ['never', 'running', 'done', 'failed', 'interrupted'].includes(d.state) ? d.state : 'never',
    extractionWarnings: asArray(d.extraction_warnings).map(str).filter(Boolean),
    busyOther: d.busy_other ? { title: str(d.busy_other.title) } : null,
    running: d.running ? { startedAt: str(d.running.started_at), by: str(d.running.by), elapsed: Number(d.running.elapsed_s) || 0 } : null,
    lastAttempt: d.last_attempt ? { status: str(d.last_attempt.status), message: str(d.last_attempt.message) } : null,
    result: r ? {
      checkedAt: str(r.checked_at), by: str(r.by),
      freshness: ['current', 'equivalent', 'outdated', 'unknown'].includes(r.freshness) ? r.freshness : 'unknown',
      rows, newIds: asArray(r.new_ids).map(str),
      counts: { meets: 0, partial: 0, not_met: 0, unverified: 0, person: 0, people_score: 0, ...asObject(r.counts) },
      totals: { max: n(t.max_marks), proven: n(t.proven_marks), possible: n(t.possible_marks), person: n(t.needs_person_marks), notAvailable: n(t.not_available_marks) },
      totalsComplete: r.totals_complete !== false,
      marksReliable: r.marks_reliable !== false,
      marksNote: readable(r.marks_note),
      warnings: asArray(r.warnings).map(readable).filter(Boolean),
      minimums: asArray(r.heading_minimums).filter((m) => m && typeof m === 'object').map((m) => ({
        name: str(m.name), percent: n(m.min_percent), need: n(m.need), max: n(m.max_marks), proven: n(m.proven_marks), best: n(m.highest_possible), state: str(m.state),
      })),
    } : null,
  }
}

/** The papers behind one unit (a project, a certificate ...). */
export function unitProof(row, unit) {
  const ids = new Set(unit.evidenceIds)
  return row.evidence.filter((e) => ids.has(e.id))
}

/** A group row (a heading with sub-rows): the sums of its shown children, or null when none is shown. */
export function sumRows(rows, ids) {
  const shown = ids.map((id) => rows[id]).filter((r) => r && r.shown)
  if (!shown.length) return null
  const add = (k) => Math.round(shown.reduce((s, r) => s + (r[k] || 0), 0) * 100) / 100
  return { proven: add('proven'), possible: add('possible'), person: add('person'), complete: shown.length === ids.length }
}
