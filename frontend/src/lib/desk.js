// Company-side bid-desk workflow API client and readiness helpers.
import { currentUsername } from './auth.js'
import { num } from './format.js'
import { walk } from './tqTree.js'

const API = '/api'
const EVALUATOR_KEY = 'tender-desk-evaluator'

/** The name recorded on checks and decisions: the signed-in user (the server records the same). */
export function getEvaluator() {
  const signedIn = currentUsername()
  if (signedIn) return signedIn
  try {
    return window.localStorage.getItem(EVALUATOR_KEY)?.trim() || 'Bid Team'
  } catch {
    return 'Bid Team'
  }
}

export function setEvaluator(name) {
  const clean = String(name || '').trim() || 'Bid Team'
  try {
    window.localStorage.setItem(EVALUATOR_KEY, clean)
  } catch { /* ignore */ }
  return clean
}

export const PIPELINE_STAGES = [
  { key: 'new', label: 'New', tone: 'muted' },
  { key: 'screening', label: 'Screening', tone: 'info' },
  { key: 'decided', label: 'Bid decided', tone: 'ok' },
  { key: 'preparing', label: 'Preparing', tone: 'amend' },
  { key: 'submitted', label: 'Submitted', tone: 'info' },
  { key: 'result', label: 'Result', tone: 'ok' },
]

export const DISCARDED_STAGE = { key: 'discarded', label: 'Discarded (No-bid)', short: 'Discarded', tone: 'bad' }

export const CRITERION_STATUSES = [
  { key: 'meets', label: 'Meets', short: 'Meets', tone: 'ok', icon: 'checkCircle', noteRequired: false },
  { key: 'not_met', label: "Doesn't meet", short: "Doesn't meet", tone: 'bad', icon: 'xCircle', noteRequired: true },
  { key: 'need_doc', label: 'Need a document', short: 'Need doc', tone: 'warn', icon: 'clock', noteRequired: true },
  { key: 'not_checked', label: 'Not checked', short: 'Unchecked', tone: 'muted', icon: 'circle', noteRequired: false },
]

export function criterionStatusMeta(status) {
  return CRITERION_STATUSES.find((s) => s.key === status) || CRITERION_STATUSES[3]
}

export function effectiveStage(desk) {
  if (!desk) return 'new'
  if (desk.decision?.value === 'no_bid') return 'discarded'
  if (desk.stage && desk.stage !== 'screening') return desk.stage
  const c = desk.criteria || {}
  const checked = typeof c.meets === 'number'
    ? (c.meets || 0) + (c.not_met || 0) + (c.need_doc || 0)
    : Object.keys(c).length
  const scored = typeof desk.scored === 'number' ? desk.scored : Object.keys(desk.scores || {}).length
  const audits = typeof desk.audit_entries === 'number' ? desk.audit_entries : (desk.audit?.length || 0)
  return checked > 0 || scored > 0 || audits > 0 ? 'screening' : 'new'
}

export function stageBadge(desk) {
  const eff = effectiveStage(desk)
  if (eff === 'discarded') return { label: 'No-bid', tone: 'bad' }
  if (eff === 'result') {
    const r = desk?.result?.value
    if (r === 'won') return { label: 'Won', tone: 'ok' }
    if (r === 'lost') return { label: 'Lost', tone: 'bad' }
    if (r === 'cancelled') return { label: 'Cancelled', tone: 'muted' }
    return { label: 'Result', tone: 'muted' }
  }
  const found = PIPELINE_STAGES.find((s) => s.key === eff)
  return found ? { label: found.label, tone: found.tone } : { label: 'New', tone: 'muted' }
}

export function computeReadiness(view, desk) {
  const bidRows = (view?.eligibility?.rows || []).filter((r) => r.stage === 'bid' && !r.inactive)
  const criteria = desk?.criteria || {}
  let meets = 0
  let notMet = 0
  let needDoc = 0
  let unchecked = 0
  const blockers = []
  for (const row of bidRows) {
    const entry = criteria[row.id]
    const st = entry?.status || 'not_checked'
    if (st === 'meets') meets += 1
    else if (st === 'not_met') {
      notMet += 1
      blockers.push({ row, status: st, note: entry.note || '', by: entry.by || '', at: entry.at || '' })
    } else if (st === 'need_doc') {
      needDoc += 1
      blockers.push({ row, status: st, note: entry.note || '', by: entry.by || '', at: entry.at || '' })
    } else {
      unchecked += 1
    }
  }
  for (const row of (view?.eligibility?.rows || []).filter((r) => r.stage !== 'bid' && !r.inactive)) {
    const entry = criteria[row.id]
    if (entry && (entry.status === 'not_met' || entry.status === 'need_doc')) {
      blockers.push({ row, status: entry.status, note: entry.note || '', by: entry.by || '', at: entry.at || '' })
    }
  }

  const scores = desk?.scores || {}
  let selfScore = 0
  let scoredCount = 0
  let leafCount = 0
  if (view?.technical?.tree) {
    walk(view.technical.tree, (n) => {
      if (n.children.length > 0 || n.qualitative) return
      leafCount += 1
      const sc = n.id ? scores[n.id] : null
      if (sc && num(sc.marks) !== null) {
        selfScore += num(sc.marks)
        scoredCount += 1
      }
    })
  }
  selfScore = Math.round(selfScore * 100) / 100
  const statedTotal = view?.technical?.totals?.stated ?? view?.technical?.totals?.computed ?? null
  const minTech = num(view?.method?.min_technical_score)
  const meetsMin = minTech !== null && scoredCount > 0 ? selfScore >= minTech : null

  return {
    eligibility: { total: bidRows.length, checked: meets + notMet + needDoc, meets, notMet, needDoc, unchecked },
    blockers,
    technical: { selfScore, scoredCount, leafCount, statedTotal, minTech, meetsMin },
  }
}

async function apiJson(url, options) {
  const r = await fetch(url, options)
  const body = await r.json().catch(() => ({}))
  if (!r.ok) {
    const msg = typeof body.detail === 'string'
      ? body.detail
      : Array.isArray(body.detail) ? body.detail.map((d) => d.msg || String(d)).join('; ') : `Request failed (${r.status})`
    throw new Error(msg)
  }
  return body
}

export function fetchDesk(jobId) {
  return apiJson(`${API}/jobs/${jobId}/desk`)
}

export function saveCriterion(jobId, payload) {
  return apiJson(`${API}/jobs/${jobId}/desk/criteria`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function saveScore(jobId, payload) {
  return apiJson(`${API}/jobs/${jobId}/desk/scores`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function saveDecision(jobId, payload) {
  return apiJson(`${API}/jobs/${jobId}/desk/decision`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function saveStage(jobId, payload) {
  return apiJson(`${API}/jobs/${jobId}/desk/stage`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function formatTimestamp(iso) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return d.toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
  } catch {
    return iso
  }
}
