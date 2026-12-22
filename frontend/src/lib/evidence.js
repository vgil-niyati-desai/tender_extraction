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
  error: { label: 'Could not be checked', tone: 'muted', short: 'Not checked' },
  changed: { label: 'Tender changed, check again', tone: 'muted', short: 'Check again' },
}

/** The suggestion meta for one criterion result (declarations and errors first). */
export function suggestionOf(c) {
  if (!c) return null
  if (c.error) return SUGGESTION.error
  if (c.basis === 'declaration') return SUGGESTION.declaration
  return SUGGESTION[c.verdict] || SUGGESTION['Unable to Verify']
}

/** A result needs a person's attention: Does Not Meet, or the engine flagged it for review. */
export function needsCheck(c) {
  return Boolean(c && !c.error && (c.verdict === 'Does Not Meet' || c.needs_review))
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
    .replace(/\[[^\]]{1,120}\]\s*(?:Meets|Partially Meets|Does Not Meet|Unable to Verify)\s*:\s*/g, '')
    .replace(/^(?:Meets|Partially Meets|Does Not Meet|Unable to Verify)\s*:\s*/, '')
    .replace(/\s{2,}/g, ' ').trim()
}

function normCriterion(raw) {
  const c = asObject(raw)
  const shown = Boolean(c.shown)
  const out = { link: str(c.link) || 'unchanged', shown }
  if (!shown) return out
  return {
    ...out,
    verdict: str(c.verdict),
    basis: str(c.basis),
    needs_review: Boolean(c.needs_review),
    review_reasons: asArray(c.review_reasons).map(str).filter(Boolean),
    explanation: cleanExplanation(c.explanation),
    parts: asArray(c.parts).filter((p) => p && typeof p === 'object').map((p) => ({
      part: str(p.part), verdict: str(p.verdict), explanation: cleanExplanation(p.explanation),
      gaps: asArray(p.gaps).map(str).filter(Boolean), fixable: asArray(p.fixable).map(str).filter(Boolean),
      needs_review: asArray(p.needs_review).map(str).filter(Boolean), evidence_ids: asArray(p.evidence_ids).map(str),
    })),
    evidence: asArray(c.evidence).filter((e) => e && typeof e === 'object').map((e) => ({
      id: str(e.id), file: str(e.file_name), type: str(e.document_type), date: str(e.document_date),
      project: str(e.project_title), client: str(e.client), page: e.page ?? null, quote: str(e.quote),
      fact: str(e.fact), template: str(e.template_level),
    })),
    gaps: asArray(c.gaps).map(str).filter(Boolean),
    fixable: asArray(c.fixable).map(str).filter(Boolean),
    actions: asArray(c.actions).map(str).filter(Boolean),
    error: Boolean(c.error),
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
    busyOther: d.busy_other ? { title: str(d.busy_other.title) } : null,
    running: d.running ? { startedAt: str(d.running.started_at), by: str(d.running.by), elapsed: Number(d.running.elapsed_s) || 0 } : null,
    lastAttempt: d.last_attempt ? { status: str(d.last_attempt.status), message: str(d.last_attempt.message),
      finishedAt: str(d.last_attempt.finished_at), startedAt: str(d.last_attempt.started_at) } : null,
    result: r ? {
      checkedAt: str(r.checked_at), by: str(r.by),
      freshness: ['current', 'equivalent', 'outdated', 'unknown'].includes(r.freshness) ? r.freshness : 'unknown',
      counts: { meets: 0, partial: 0, not_met: 0, unverified: 0, declaration: 0, ...asObject(r.counts) },
      criteria, newIds: asArray(r.new_ids).map(str),
    } : null,
  }
}

/** Load the evidence state for a job; poll while a check runs; start a check. */
export function useEvidence(jobId, { enabled = true } = {}) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const timer = useRef(null)

  const load = useCallback(async () => {
    if (!jobId || !enabled) return null
    try {
      const r = await fetch(`/api/jobs/${jobId}/evidence`)
      if (!r.ok) return null
      const next = normaliseEvidence(await r.json())
      setData(next)
      return next
    } catch {
      return null
    }
  }, [jobId, enabled])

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
      const r = await fetch(`/api/jobs/${jobId}/evidence/check`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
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
  }, [jobId, load])

  return { data, error, starting, start, reload: load }
}

/** "14 min" / "45 s" for a running check. */
export function elapsedText(seconds) {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  return `${Math.round(s / 60)} min`
}
