import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { cleanExplanation, needsCheck, normaliseEvidence, readableFile, suggestionOf } from '../lib/evidence.js'
import { EvidenceDetail, EvidenceSummary, EvidenceTag } from '../sections/EvidenceCheck.jsx'

const crit = (over = {}) => ({ link: 'unchanged', shown: true, verdict: 'Meets', basis: 'evidence', needs_review: false, review_reasons: [],
  explanation: 'Public Limited Company', parts: [{ part: 'Legal entity', verdict: 'Meets', explanation: 'ok' }],
  evidence: [{ id: 'E1', file_name: 'Tax - GST.pdf', document_type: 'GST Registration Certificate', page: 1, quote: 'Constitution of Business Public Limited Company' }],
  gaps: [], fixable: [], actions: [], error: false, ...over })
const payload = (criteria, extra = {}) => ({ state: 'done', busy_other: null, running: null, last_attempt: null,
  result: { run_id: 'r1', checked_at: '2026-12-22T10:00:00Z', by: 'admin', freshness: 'current', counts: { meets: 1 }, criteria, new_ids: [] }, ...extra })
const ev = (raw) => ({ data: normaliseEvidence(raw), error: '', starting: false, start: () => {} })

describe('evidence suggestions', () => {
  it('normalises the API, ignoring unknown fields and tolerating missing ones', () => {
    const d = normaliseEvidence({ ...payload({ 'PQ-1': crit({ extra_field: 1 }), 'PQ-2': { link: 'changed', shown: false } }), surprise: true })
    expect(d.state).toBe('done')
    expect(d.result.criteria['PQ-1']).toMatchObject({ shown: true, verdict: 'Meets' })
    expect(d.result.criteria['PQ-2']).toEqual({ link: 'changed', shown: false })
    expect(normaliseEvidence({}).state).toBe('never')
    expect(normaliseEvidence({ state: 'weird', result: { freshness: 'odd' } }).result.freshness).toBe('unknown')
  })

  it('reads Unable to Verify as no proof yet, declarations as yours, and flags Does Not Meet / needs review', () => {
    expect(suggestionOf(crit({ verdict: 'Unable to Verify' })).label).toBe('No proof found yet')
    expect(suggestionOf(crit({ verdict: 'Unable to Verify', basis: 'declaration' })).label).toBe('You declare this')
    expect(needsCheck(crit({ verdict: 'Does Not Meet' }))).toBe(true)
    expect(needsCheck(crit({ needs_review: true }))).toBe(true)
    expect(needsCheck(crit())).toBe(false)
    expect(readableFile('CA_Certificate_FY24-25.pdf')).toBe('CA Certificate FY24-25')
    expect(cleanExplanation('[Legal entity] Meets: Public Limited Company; [Years] Unable to Verify: no date')).toBe('Public Limited Company; no date')
  })

  it('never shows a verdict for a changed criterion, and says Not checked outside the bid stage', () => {
    const e = ev(payload({ 'PQ-2': { link: 'changed', shown: false } }))
    const changed = renderToStaticMarkup(<EvidenceTag ev={e} row={{ id: 'PQ-2', stage: 'bid' }} />)
    expect(changed).toContain('Tender changed, check again')
    expect(changed).not.toContain('Suggested:')
    expect(renderToStaticMarkup(<EvidenceTag ev={e} row={{ id: 'PQ-9', stage: 'submission' }} />)).toContain('Not checked')
    const detail = renderToStaticMarkup(<EvidenceDetail ev={ev(payload({ 'PQ-1': crit({ verdict: 'Does Not Meet', needs_review: true, review_reasons: ['Read the certificate.'] }) }))} row={{ id: 'PQ-1', stage: 'bid' }} />)
    expect(detail).toContain('Check this.')
    expect(detail).toContain('Read the certificate.')
    expect(detail).toContain('Tax - GST')
  })

  it('summary covers never checked, running, outdated and failed states', () => {
    expect(renderToStaticMarkup(<EvidenceSummary ev={ev({ state: 'never' })} />)).toContain('Not checked yet')
    expect(renderToStaticMarkup(<EvidenceSummary ev={ev({ state: 'running', running: { elapsed_s: 90 } })} />)).toContain('Checking…')
    const outdated = payload({}, {})
    outdated.result.freshness = 'outdated'
    expect(renderToStaticMarkup(<EvidenceSummary ev={ev(outdated)} />)).toContain('The tender changed after this check')
    const failed = payload({}, { state: 'failed', last_attempt: { status: 'failed', message: 'Company documents could not be reached. The previous result is kept.' } })
    const html = renderToStaticMarkup(<EvidenceSummary ev={ev(failed)} />)
    expect(html).toContain('could not be reached')
    expect(html).toContain('Check again')
  })
})
