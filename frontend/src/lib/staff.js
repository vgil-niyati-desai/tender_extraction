// Key staff (backend/app/staff_check.py): the tender's demands about the bidder's people, and suggestions from VGIL's documents.
// Every staff kind is closed (DECISIONS 29): a judged row reads "A person decides". Never touches the team's own marking.
import { asArray, asObject, str } from './format.js'
import { normaliseEvidence, readable } from './evidence.js'

export const STAGE_LABEL = { bid: 'To qualify', scoring: 'Earns marks', post_award: 'After award', submission: 'With the bid' }

/** GET /api/jobs/{id}/staff: the eligibility-shaped check plus the demands as read. */
export function normaliseStaff(raw) {
  const d = asObject(raw)
  const base = normaliseEvidence(d)
  const dem = asObject(d.demands)
  const reading = dem.reading && typeof dem.reading === 'object' ? dem.reading : null
  return {
    ...base,
    demands: {
      read: Boolean(dem.read),
      complete: Boolean(reading?.complete), // false: a failed or incomplete reading, never proof that the tender asks nothing
      warnings: asArray(reading?.warnings).map(readable).filter(Boolean),
      rows: asArray(dem.rows).filter((r) => r && typeof r === 'object' && r.id).map((r) => ({
        id: str(r.id), title: readable(r.title) || 'Staff demand', requirement: str(r.requirement), stage: str(r.stage), kind: str(r.staff_kind),
        page: str(r.rfp_page), proof: str(r.evidence_required), marks: r.marks ?? null, judged: Boolean(r.judged),
        roles: asArray(r.roles).map(str).filter(Boolean),
      })),
    },
  }
}
