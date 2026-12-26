// Second deploy (DECISIONS 29): no answer of a closed kind on ANY tab, staff shown as "A person decides", commercial and financial labelled
// "Read from the tender: check against the tender" with every default limit marked "default, to confirm", and the agreed 10 tabs.
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { SECTIONS } from '../Analysis.jsx'
import { normaliseEvidence } from '../lib/evidence.js'
import { normaliseStaff } from '../lib/staff.js'
import { normaliseTechnical } from '../lib/techEvidence.js'
import { EvidenceDetail, EvidenceSummary } from '../sections/EvidenceCheck.jsx'
import { StaffSection } from '../sections/TeamProduct.jsx'
import { TechnicalDetail, TechnicalSummary } from '../sections/TechnicalEvidence.jsx'
import { CommercialTerms } from '../sections/Commercial.jsx'
import { Limits, READ_LABEL, ReadFromTender } from '../components/TermsRead.jsx'

const ANSWER = /\b(?:Meets|Partly meets|Partially Meets|Does not meet|Does Not Meet|Full marks proven|Some marks proven)\b/
const VERDICTS = ['Meets', 'Partially Meets', 'Does Not Meet', 'Unable to Verify']

// a closed row as the gate leaves it: verdict Unable to Verify, a person decides; what the matcher said is gone from every text
const closed = (id, said) => ({ link: 'unchanged', shown: true, verdict: 'Unable to Verify', basis: 'evidence', needs_review: true,
  review_reasons: ['A person decides: the app may not yet decide this kind of condition (Key staff: named people for a role).'],
  explanation: 'A person decides: the app may not yet decide this kind of condition (Key staff: named people for a role).\nWhat was found: 12 years as project manager',
  parts: [{ part: 'Project Manager', verdict: 'Unable to Verify', explanation: '12 years as project manager', gaps: [], fixable: [], needs_review: [], evidence_ids: ['E1'], actions: [] }],
  evidence: [{ id: 'E1', file_name: 'CV_Person_A.pdf', document_type: 'CV', page: 1, quote: 'Project Manager, 12 years', pms_doc_id: 'bbbbbbbbbbbbbbbbbbbbbb01' }],
  gaps: [], fixable: [], actions: [], error: false, person_decides: true, kinds_not_passed: ['Key staff: named people for a role'],
  hint: 'All parts found, please confirm.', also_read: [], _matcher_said: said, id })
const ev = (data) => ({ data, error: '', starting: false, start: () => {} })

describe('a closed kind shows no answer on any tab', () => {
  it('eligibility: summary and detail, whatever the matcher said', () => {
    for (const said of VERDICTS) {
      const e = ev(normaliseEvidence({ state: 'done', result: { run_id: 'r', freshness: 'current', counts: { person: 1 }, criteria: { 'PQ-1': closed('PQ-1', said) }, new_ids: [] } }))
      expect(renderToStaticMarkup(<EvidenceDetail ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)).not.toMatch(ANSWER)
      expect(renderToStaticMarkup(<EvidenceSummary ev={e} />)).not.toMatch(/<strong>0<\/strong> (?:meets|partly meets|does not meet)/)
    }
  })

  it('technical: summary and detail', () => {
    for (const said of VERDICTS) {
      const t = ev(normaliseTechnical({ state: 'done', result: { run_id: 'r', freshness: 'current', rows: { 'TQ-1': { link: 'unchanged', shown: true, id: 'TQ-1', covered: true, verdict: 'Unable to Verify',
        person_decides: true, kinds_not_passed: ['Past work and similar projects'], summary: 'Found by the app, a person confirms it: ERP for X.', max_marks: 10, proven_marks: 0, possible_marks: 10,
        needs_person_marks: 0, not_available_marks: 0, units: [], evidence: [], to_get: [], to_confirm: [], needs_review: [], also_read: [], _matcher_said: said } },
        new_ids: [], counts: { person: 1 }, totals: { max_marks: 10, proven_marks: 0, possible_marks: 10, needs_person_marks: 0, not_available_marks: 0 }, totals_complete: true, marks_reliable: true, warnings: [], heading_minimums: [] } }))
      expect(renderToStaticMarkup(<TechnicalDetail te={t} node={{ id: 'TQ-1', children: [] }} />)).not.toMatch(ANSWER)
      expect(renderToStaticMarkup(<TechnicalSummary te={t} />)).not.toMatch(ANSWER)
    }
  })

  it('team & product: every staff row reads A person decides, with its papers, and the rows not checked say so', () => {
    for (const said of VERDICTS) {
      const raw = { state: 'done', result: { run_id: 'r', freshness: 'current', counts: { person: 2 }, criteria: { 'ST-1': closed('ST-1', said), 'ST-2': closed('ST-2', said) }, new_ids: [] },
        demands: { read: true, reading: { warnings: [] }, rows: [
          { id: 'ST-1', title: 'Project Manager', requirement: 'Project Manager with 10 years', stage: 'bid', staff_kind: 'role', rfp_page: 'p.21', judged: true, roles: ['Project Manager'] },
          { id: 'ST-2', title: 'Number of employees', requirement: 'At least 50 IT professionals', stage: 'scoring', staff_kind: 'headcount', rfp_page: 'p.20', marks: 5, judged: true, roles: [] },
          { id: 'ST-3', title: 'Onsite engineer', requirement: 'One onsite engineer after award', stage: 'post_award', staff_kind: 'role', rfp_page: 'p.40', judged: false, roles: ['Onsite engineer'] }] } }
      const e = ev(normaliseStaff(raw))
      const page = renderToStaticMarkup(<StaffSection ev={e} />)
      expect(page).not.toMatch(ANSWER)
      expect(page.match(/Suggested: A person decides/g)).toHaveLength(2)
      for (const s of ['To qualify', 'Earns marks', 'After award', 'Not checked', '5 marks']) expect(page).toContain(s)
      const detail = renderToStaticMarkup(<EvidenceDetail ev={e} row={{ id: 'ST-2', stage: 'bid' }} />) // a scored row is checked like a bid-stage row
      for (const s of ['A person decides', 'CV Person A', 'View document', 'All parts found, please confirm.']) expect(detail).toContain(s)
      expect(detail).not.toMatch(ANSWER)
    }
  })

  it('team & product: a tender read before staff demands existed, and reading gaps, say so', () => {
    expect(renderToStaticMarkup(<StaffSection ev={ev(normaliseStaff({ state: 'never', demands: { read: false, rows: [] } }))} />)).toContain('analysed before its staff demands were read')
    const gaps = renderToStaticMarkup(<StaffSection ev={ev(normaliseStaff({ state: 'never', demands: { read: true, reading: { warnings: ['Staff requirements: no answer for rfp.pdf p.20'] }, rows: [] } }))} />)
    expect(gaps).toContain('Not everything was read')
  })

  it('commercial: the exemption answer of a closed kind reads A person decides, never met', () => {
    const data = { read: true, status: { commercial_terms: {}, price_schedule: {}, price_rules: {} }, terms: [{ id: 'CT-1', topic: 'emd_exemption', name: 'EMD exemption', text: 'MSEs are exempt from EMD.',
      flag: 'check', reasons: [], group: 'bid', file: 'rfp.pdf', page: 3 }], term_findings: [], silent: { topics: [] },
    profile: { version: '1', problems: [], unconfirmed: 15, limits: [] }, price_lines: [], price_rules: [], findings: [], can_check_exemption: true,
    exemption: { checked_at: '2026-12-26T10:00:00Z', by: 'demo', answers: [{ id: 'CT-1', verdict: 'Unable to Verify', person_decides: true, explanation: 'A person decides.', if_not: 'Otherwise pay the EMD.', evidence: [], needs_review: [] }] } }
    const page = renderToStaticMarkup(<CommercialTerms data={data} />)
    expect(page).toContain('A person decides')
    expect(page).not.toMatch(ANSWER)
  })
})

describe('commercial and financial: read from the tender, limits to confirm', () => {
  it('the label is the one decided', () => {
    expect(READ_LABEL).toBe('Read from the tender: check against the tender')
    expect(renderToStaticMarkup(<ReadFromTender>x</ReadFromTender>)).toContain('Read from the tender: check against the tender')
  })

  it('every limit that nobody confirmed reads "default, to confirm"; a confirmed one says confirmed', () => {
    const limits = Array.from({ length: 15 }, (_, i) => ({ key: `k${i}`, label: `Limit ${i}`, value: i, unit: '%', confirmed: false }))
    const page = renderToStaticMarkup(<Limits limits={limits} />)
    expect(page.match(/default, to confirm/g)).toHaveLength(16) // 15 rows and the summary line
    expect(page).toContain('(15, 15 default, to confirm)')
    const one = renderToStaticMarkup(<Limits limits={[{ ...limits[0], confirmed: true }, { key: 'b', label: 'Unlimited liability', value: false, unit: 'yes/no', confirmed: false }]} />)
    expect(one).toContain('confirmed')
    expect(one).toContain('not allowed')
  })
})

it('the agreed 10 tabs, in order, with Conditions short enough to fit at 1366 px', () => {
  expect(SECTIONS.map((s) => s.key)).toEqual(['overview', 'dates', 'eligibility', 'technical', 'team', 'financial', 'amendments', 'conditions', 'documents', 'decision'])
  expect(SECTIONS.find((s) => s.key === 'team').label).toBe('Team & product')
  expect(SECTIONS.find((s) => s.key === 'conditions').label).toBe('Conditions')
})

describe('review of 9538e5b: D1 and D4', () => {
  it('D1: a reading that failed or stopped never says the tender asks nothing', () => {
    const failed = renderToStaticMarkup(<StaffSection ev={ev(normaliseStaff({ state: 'never', demands: { read: true, reading: { complete: false, warnings: ['Staff requirements: the reading failed'] }, rows: [] } }))} />)
    expect(failed).not.toContain('asks nothing')
    expect(failed).toContain('No staff demand was read; the reading was not complete. Look in the tender or analyse it again.')
    const whole = renderToStaticMarkup(<StaffSection ev={ev(normaliseStaff({ state: 'never', demands: { read: true, reading: { complete: true, warnings: [] }, rows: [] } }))} />)
    expect(whole).toContain('The tender asks nothing about the bidder&rsquo;s people.'.replace('&rsquo;', '’'))
  })

  it('D4: the parts of a row a person decides carry no answer label; a part nobody checked still says so', () => {
    const row = { ...closed('PQ-1', 'Meets'), parts: [
      { part: 'Degree', verdict: 'Meets', explanation: 'B.E. on the CV', gaps: [], fixable: [], needs_review: [], evidence_ids: ['E1'], actions: [] },
      { part: 'Years', verdict: 'Unable to Verify', explanation: '12 years', gaps: [], fixable: [], needs_review: [], evidence_ids: [], actions: [] },
      { part: 'Certificate', verdict: 'Unable to Verify', explanation: '', gaps: [], fixable: [], needs_review: [], evidence_ids: [], actions: [], unchecked_condition: 'PMP' }] }
    const e = ev(normaliseEvidence({ state: 'done', result: { run_id: 'r', freshness: 'current', counts: { person: 1 }, criteria: { 'PQ-1': row }, new_ids: [] } }))
    const html = renderToStaticMarkup(<EvidenceDetail ev={e} row={{ id: 'PQ-1', stage: 'bid' }} />)
    expect(html).not.toContain('No proof yet')
    expect(html).toContain('Not checked: confirm this yourself')
    expect(html).toContain('ev-parts no-label')
    const open = ev(normaliseEvidence({ state: 'done', result: { run_id: 'r', freshness: 'current', counts: { meets: 1 }, criteria: { 'PQ-1': { ...row, person_decides: false, verdict: 'Meets' } }, new_ids: [] } }))
    expect(renderToStaticMarkup(<EvidenceDetail ev={open} row={{ id: 'PQ-1', stage: 'bid' }} />)).toContain('No proof yet') // an open kind keeps its labels
  })
})
