import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { cleanExplanation, groupProof, pmsDocLink, needsCheck, normaliseEvidence, readable, readableDate, readableFile, suggestionOf } from '../lib/evidence.js'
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
    expect(cleanExplanation(`[${'The Bidder must have prior experience '.repeat(6)}] Meets: Match: MSP`)).toBe('Match: MSP')
  })

  it('a kind the app may not decide yet reads A person decides, with its documents and what is missing', () => {
    const c = crit({ verdict: 'Unable to Verify', person_decides: true, needs_review: true, review_reasons: ['A person decides: Turnover.'],
      explanation: 'A person decides: Turnover.\nWhat was found: average 80 crore', parts: [{ part: 'Turnover', verdict: 'Unable to Verify', explanation: 'average 80 crore' }],
      gaps: ['FY 2024-25 missing'], also_read: [{ file_name: 'Accounts.pdf', page: 3, shows: 'accounts of 2023' }] })
    const e = ev(payload({ 'PQ-1': c }))
    const html = renderToStaticMarkup(<EvidenceDetail ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)
    for (const t of ['A person decides', 'average 80 crore', 'Tax - GST', 'FY 2024-25 missing', 'Accounts, page 3: accounts of 2023']) expect(html).toContain(t)
    expect(html).not.toContain('No proof was found')
    expect(renderToStaticMarkup(<EvidenceTag ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)).toContain('A person decides')
    expect(suggestionOf(normaliseEvidence(payload({ 'PQ-1': { ...c, basis: 'declaration' } })).result.criteria['PQ-1']).label).toBe('You declare this')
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

  it('words nobody checked are said first, also when the row shows its parts', () => {
    const part = { part: 'Average turnover', verdict: 'Meets', explanation: 'average 80 crore', gaps: [], fixable: [], needs_review: [], evidence_ids: [], actions: [] }
    const over = { needs_review: true, not_checked: ['from port services'], review_reasons: ["not checked: 'from port services'", 'Read the certificate.'],
      verdict: 'Partially Meets', explanation: "Not checked: 'from port services'.\nThe turnover is shown." }
    for (const parts of [[part], [part, part]]) {
      const e = ev(payload({ 'PQ-1': crit({ ...over, parts }) }))
      const html = renderToStaticMarkup(<EvidenceDetail ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)
      expect(html.match(/from port services/g)).toHaveLength(1)
      expect(html.indexOf('Not checked:')).toBeGreaterThan(-1)
      expect(html.indexOf('Not checked:')).toBeLessThan(html.indexOf('Read the certificate.'))
      expect(renderToStaticMarkup(<EvidenceTag ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)).toContain('not all checked')
    }
    const plain = ev(payload({ 'PQ-1': crit({ explanation: 'The turnover is shown.' }) }))
    expect(renderToStaticMarkup(<EvidenceDetail ev={plain} row={{ id: 'PQ-1', stage: 'bid' }} />)).not.toContain('ot checked:')
  })

  it('a check without an answer is shown as a technical fault to run again, never as unchecked words', () => {
    const part = { part: 'Average turnover', verdict: 'Meets', explanation: 'average 80 crore', gaps: [], fixable: [], needs_review: [], evidence_ids: [], actions: [] }
    const e = ev(payload({ 'PQ-1': crit({ verdict: 'Unable to Verify', needs_review: true, not_checked: [], not_done: ['last'], parts: [part, part],
      review_reasons: ["The check could not be done (no answer), run this row again: 'last'", "check not done, run again: 'last'"],
      explanation: "The check could not be done (no answer), run this row again: 'last'. Proven: Average turnover.\nThe turnover is shown." }) }))
    const html = renderToStaticMarkup(<EvidenceDetail ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)
    expect(html).toContain('Run it again')
    expect(html).not.toContain('Not checked:')
    expect(html.match(/“last”/g)).toHaveLength(1)
    expect(renderToStaticMarkup(<EvidenceTag ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)).toContain('run again')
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

describe('readable engine wording (display only)', () => {
  it('converts amounts of 100 lakh or more to crore without changing their value', () => {
    expect(readable('average ₹12,122.13 lakh < ₹20,000.00 lakh')).toBe('Average ₹121.22 crore below ₹200 crore')
    expect(readable('turnover FY 2024-25: ₹1,201,435,081')).toBe('Turnover FY 2024-25: ₹120.14 crore')
    expect(readable('₹1,20,14,35,081 in total')).toBe('₹120.14 crore in total')
    expect(readable('₹50 lakh and ₹99.5 lakh stay')).toBe('₹50 lakh and ₹99.5 lakh stay')
    expect(readable('₹100 lakh')).toBe('₹1 crore')
    expect(readable('₹5,00,000 stays')).toBe('₹5,00,000 stays')
  })

  it('says at least / below, drops engine notes and capitalises sentences', () => {
    expect(readable('Average turnover >= ₹500 lakh, FY 2023-24 (the last 3 financial years ending 31.03.2026 (\'as on 31st March 2026\' in the requirement))'))
      .toBe('Average turnover at least ₹5 crore, FY 2023-24 (the last 3 financial years ending 31.03.2026)')
    expect(readable('net worth ≥ ₹0. profit < 5%')).toBe('Net worth at least ₹0. Profit below 5%')
    expect(readable('29.3 years (>= 3)')).toBe('29.3 years (at least 3)')
  })

  it('groups proof by document page, keeps quotes verbatim and drops a fact that repeats its quote', () => {
    const groups = groupProof([
      { id: 'E1', file: 'CA.pdf', type: 'CA Certificate', page: 1, date: '2026-08-07', quote: '2023-2024 61,46,39,455', fact: 'turnover FY 2023-24: ₹614,639,455' },
      { id: 'E2', file: 'CA.pdf', type: 'CA Certificate', page: 1, date: '2026-08-07', quote: 'Constitution of Business Public Limited Company', fact: 'GST registration: constitution of business is Public Limited Company' },
      { id: 'E3', file: 'GST.pdf', type: 'GST', page: 2, date: '', quote: 'GSTIN 27AAA', fact: '' },
    ])
    expect(groups).toHaveLength(2)
    expect(groups[0]).toMatchObject({ date: '7 Aug 2026', page: 1 })
    expect(groups[0].items[0]).toEqual({ id: 'E1', quote: '2023-2024 61,46,39,455', fact: 'Turnover FY 2023-24: ₹61.46 crore' })
    expect(groups[0].items[1].fact).toBe('')
    expect(readableDate('2026-08-07')).toBe('7 Aug 2026')
  })
})

describe('engine additions', () => {
  it('shows an unchecked condition as one to confirm, and part actions under what to do', () => {
    const c = crit({ verdict: 'Partially Meets', parts: [
      { part: 'CMMI level 3', verdict: 'Meets', explanation: 'valid', actions: ['declaration of good standing'] },
      { part: 'Condition: CMMI website', verdict: 'Unable to Verify', explanation: 'not checked automatically', unchecked_condition: 'CMMI website' },
    ] })
    const html = renderToStaticMarkup(<EvidenceDetail ev={ev(payload({ 'PQ-1': c }))} row={{ id: 'PQ-1', stage: 'bid' }} />)
    expect(html).toContain('Not checked: confirm this yourself')
    expect(html).toContain('Declaration of good standing')
  })
})

describe('similar-work cue and View document', () => {
  const similar = (verdict) => crit({ verdict, similar_work: true, evidence: [
    { id: 'E1', file_name: 'Work Order - CMDA.pdf', document_type: 'Work Order', page: 3, quote: 'Design and development of portal', pms_doc_id: '6ae82658dda165d0ad80467a' },
    { id: 'E2', file_name: 'Staff register', document_type: 'PMS record', page: null, quote: '250 employees', pms_doc_id: '' },
    { id: 'E3', file_name: 'Odd.pdf', document_type: 'x', page: 1, quote: 'q', pms_doc_id: 'nothex!' },
  ] })
  const open = (c) => renderToStaticMarkup(<EvidenceDetail ev={ev(payload({ 'PQ-4': c }))} row={{ id: 'PQ-4', stage: 'bid' }} />)

  it('flags every similar-work suggestion, even Meets, once', () => {
    const html = open(similar('Meets'))
    expect(html).toContain('Check this.')
    expect(html).toContain('Similar work is judged automatically and can be wrong')
    expect(renderToStaticMarkup(<EvidenceTag ev={ev(payload({ 'PQ-4': similar('Meets') }))} row={{ id: 'PQ-4', stage: 'bid' }} />)).toContain('Check this')
    expect(open(similar('Unable to Verify'))).toContain('Suitable projects can be missed')
    expect(open(crit({ verdict: 'Meets', check_types: ['turnover'] }))).not.toContain('Check this')
    expect(open(crit({ verdict: 'Unable to Verify', basis: 'declaration', similar_work: true }))).not.toContain('Check this')
    expect(open(crit())).not.toContain('Check this')
    const both = open(crit({ verdict: 'Does Not Meet', similar_work: true, needs_review: true, review_reasons: ['Two readings disagree.'] }))
    expect(both.match(/Check this\./g)).toHaveLength(1)
    expect(both).toContain('Two readings disagree.')
  })

  it('links each document to PMS at its page, and only real document ids', () => {
    const html = open(similar('Meets'))
    expect(html).toContain('href="https://pms.vgilinfra.com/api/documents/6ae82658dda165d0ad80467a/file?disposition=inline#page=3"')
    expect(html).toContain('rel="noopener noreferrer"')
    expect(html.match(/View document/g)).toHaveLength(1)
    expect(html).toContain('Opens in PMS. Sign in there first.')
    expect(pmsDocLink('6ae82658dda165d0ad80467a', 'scan.jpg', 2)).toBe('https://pms.vgilinfra.com/api/documents/6ae82658dda165d0ad80467a/file?disposition=inline')
    expect(pmsDocLink('6AE8', 'a.pdf', 1)).toBeNull()
    expect(open(crit())).not.toContain('View document')
  })
})
