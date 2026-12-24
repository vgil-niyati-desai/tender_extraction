import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { normaliseEvidence } from '../lib/evidence.js'
import { normaliseTechnical, sumRows, techSuggestionOf } from '../lib/techEvidence.js'
import { EvidenceDetail, EvidenceSummary, EvidenceTag } from '../sections/EvidenceCheck.jsx'
import { TechnicalCell, TechnicalDetail, TechnicalSummary } from '../sections/TechnicalEvidence.jsx'

// What the screen may never say for a kind the app may not decide yet (DECISIONS 13).
const ANSWER = /\b(?:Meets|Does not meet|Does Not Meet|Partly meets|Partially Meets|Full marks proven|Some marks proven|No marks)\b/

const evidence = [
  { id: 'E1', file_name: 'Work_Completion_Certificate.pdf', document_type: 'Completion Certificate', page: 1, quote: 'Work Order Date: 01/01/2015',
    fact: 'award date 2015-01-01', pms_doc_id: '6a954a67e1fa19e1090eb968', project_title: 'ERP for MSAMB', client: 'MSAMB' },
  { id: 'E2', file_name: 'Incorporation VGIL.pdf', document_type: 'Incorporation Certificate', page: 1, quote: 'incorporated on 12 September 1997', fact: 'incorporated 1997-09-12' },
]
const closedRow = (over = {}) => ({
  link: 'unchanged', shown: true, id: 'TQ-1', title: 'Years in software', max_marks: 10, error: false, covered: true,
  verdict: 'Unable to Verify', person_decides: true, kinds_not_passed: ['Years in a line of work'],
  summary: 'Found by the app, a person confirms it: ERP for MSAMB (12 years).', marks_calculated: true,
  proven_marks: 0, possible_marks: 10, needs_person_marks: 0, not_available_marks: 0, person_reason: null,
  units: [{ unit: 'ERP for MSAMB: 12 years', client: 'MSAMB', status: 'possible', why: ['found by the app, not confirmed by a person'],
    to_get: 'a person confirms what the papers of ERP for MSAMB show', evidence_ids: ['E1'] }],
  evidence, to_get: ['a person confirms what the papers of ERP for MSAMB show', 'its earliest work order in Software Development'],
  to_confirm: [], needs_review: ['A person decides: the app may not yet decide this kind of condition (Years in a line of work).'],
  also_read: [{ file_name: 'Annual_Report.pdf', page: 4, shows: 'software services since 2009' }], ...over,
})
const peopleRow = { link: 'unchanged', shown: true, id: 'TQ-8', title: 'Presentation', max_marks: 10, error: false, covered: false, verdict: null,
  person_decides: false, kinds_not_passed: [], summary: '', proven_marks: null, possible_marks: null, needs_person_marks: 10, not_available_marks: null,
  person_reason: 'people give these marks (presentation)', units: [], evidence: [], to_get: [], to_confirm: [], needs_review: [], also_read: [] }
const payload = (rows, extra = {}) => ({
  state: 'done', busy_other: null, running: null, last_attempt: null,
  result: { run_id: 'r1', checked_at: '2026-12-24T10:00:00Z', by: 'admin', freshness: 'current', rows, new_ids: [],
    counts: { person: 1, people_score: 1 }, totals: { max_marks: 20, proven_marks: 0, possible_marks: 10, needs_person_marks: 10, not_available_marks: 0 },
    totals_complete: true, marks_reliable: true, marks_note: null, warnings: [], heading_minimums: [], ...extra },
})
const te = (raw) => ({ data: normaliseTechnical(raw), error: '', starting: false, start: () => {} })
const leaf = (id) => ({ id, children: [] })

describe('technical suggestions', () => {
  it('normalises the API, ignoring unknown fields and tolerating missing ones', () => {
    const d = normaliseTechnical({ ...payload({ 'TQ-1': closedRow({ extra: 1 }), 'TQ-2': { link: 'changed', shown: false } }), surprise: 1 })
    expect(d.result.rows['TQ-1']).toMatchObject({ shown: true, possible: 10, proven: 0, personDecides: true })
    expect(d.result.rows['TQ-2']).toEqual({ link: 'changed', shown: false })
    expect(d.result.totals).toMatchObject({ max: 20, proven: 0, possible: 10, person: 10 })
    expect(normaliseTechnical({}).state).toBe('never')
    expect(normaliseTechnical({ result: { freshness: 'odd' } }).result.freshness).toBe('unknown')
  })

  it('a closed kind reads A person decides, with marks, papers, View document and what to enclose, and no answer', () => {
    const t = te(payload({ 'TQ-1': closedRow(), 'TQ-8': peopleRow }))
    const html = renderToStaticMarkup(<TechnicalDetail te={t} node={leaf('TQ-1')} />)
    for (const s of ['A person decides', 'Years in a line of work', 'Possible', 'For a person to score', 'ERP for MSAMB: 12 years', 'View document',
      'https://pms.vgilinfra.com/api/documents/6a954a67e1fa19e1090eb968/file?disposition=inline#page=1', 'To enclose:', 'Its earliest work order in Software Development',
      'Incorporation VGIL', 'Annual Report, page 4: software services since 2009']) expect(html).toContain(s)
    expect(html).not.toMatch(ANSWER)
    expect(html.match(/[Aa] person confirms what the papers of ERP for MSAMB show/g)).toHaveLength(1) // said once, under its project
    const cell = renderToStaticMarkup(<TechnicalCell te={t} node={leaf('TQ-1')} />)
    expect(cell).toContain('+10 possible')
    expect(renderToStaticMarkup(<TechnicalCell te={t} node={leaf('TQ-8')} />)).toContain('Person scores')
    const summary = renderToStaticMarkup(<TechnicalSummary te={t} />)
    for (const s of ['Suggested marks from company documents', 'Check again', '1</strong> row: a person decides', 'scored by people', 'Our score']) expect(summary).toContain(s)
    expect(summary).not.toMatch(ANSWER)
  })

  it('whatever the matcher wrote, a row the gate closed never shows an answer', () => {
    for (const verdict of ['Meets', 'Partially Meets', 'Does Not Meet', 'Unable to Verify']) {
      const t = te(payload({ 'TQ-1': closedRow({ verdict }) }))
      expect(techSuggestionOf(t.data.result.rows['TQ-1']).label).toBe('A person decides')
      expect(renderToStaticMarkup(<TechnicalDetail te={t} node={leaf('TQ-1')} />)).not.toMatch(ANSWER)
    }
  })

  it('an open kind shows its proven marks; people-scored rows and errors say so', () => {
    const t = te(payload({ 'TQ-1': closedRow({ verdict: 'Meets', person_decides: false, kinds_not_passed: [], proven_marks: 10, possible_marks: 0 }) }))
    expect(renderToStaticMarkup(<TechnicalDetail te={t} node={leaf('TQ-1')} />)).toContain('Full marks proven')
    expect(techSuggestionOf({ covered: false })).toMatchObject({ label: 'For a person to score' })
    expect(techSuggestionOf({ error: true })).toMatchObject({ label: 'Could not be checked' })
  })

  it('a changed row shows no suggestion, the totals say what they leave out, and unreliable marks show none', () => {
    const t = te(payload({ 'TQ-1': { link: 'changed', shown: false } }, { freshness: 'outdated', totals_complete: false }))
    expect(renderToStaticMarkup(<TechnicalCell te={t} node={leaf('TQ-1')} />)).toContain('Check again')
    expect(renderToStaticMarkup(<TechnicalDetail te={t} node={leaf('TQ-1')} />)).toContain('The tender changed for this row')
    const summary = renderToStaticMarkup(<TechnicalSummary te={t} />)
    expect(summary).toContain('leave out rows that changed')
    expect(summary).toContain('Results for changed rows are hidden')
    const none = renderToStaticMarkup(<TechnicalSummary te={te(payload({}, { marks_reliable: false, marks_note: 'the scheme is printed twice' }))} />)
    expect(none).toContain('No marks are suggested for this tender: The scheme is printed twice')
  })

  it('a heading adds up its shown sub-rows', () => {
    const rows = normaliseTechnical(payload({ 'TQ-5a': closedRow({ id: 'TQ-5a', possible_marks: 2 }), 'TQ-5b': closedRow({ id: 'TQ-5b', possible_marks: 5 }) })).result.rows
    expect(sumRows(rows, ['TQ-5a', 'TQ-5b'])).toMatchObject({ proven: 0, possible: 7, complete: true })
    expect(sumRows(rows, ['TQ-9'])).toBeNull()
  })

  it('not checked yet and while running', () => {
    expect(renderToStaticMarkup(<TechnicalSummary te={te({ state: 'never' })} />)).toContain('Check documents')
    expect(renderToStaticMarkup(<TechnicalSummary te={te({ state: 'running', running: { elapsed_s: 90 } })} />)).toContain('2 min so far')
  })
})

describe('eligibility: a closed kind on every part of the screen', () => {
  const crit = (verdict) => ({ link: 'unchanged', shown: true, verdict: 'Unable to Verify', basis: 'evidence', needs_review: true,
    review_reasons: ['A person decides: the app may not yet decide this kind of condition (Turnover).'],
    explanation: 'A person decides: the app may not yet decide this kind of condition (Turnover).\nWhat was found: average 80 crore',
    parts: [{ part: 'Average turnover', verdict: 'Unable to Verify', explanation: 'average 80 crore', gaps: [], fixable: [], needs_review: [], evidence_ids: ['E1'], actions: [] }],
    evidence: [{ id: 'E1', file_name: 'CA_Certificate.pdf', document_type: 'CA Certificate', page: 2, quote: 'Turnover 80 Cr', pms_doc_id: '6a954a67e1fa19e1090eb968' }],
    gaps: [], fixable: [], actions: [], error: false, person_decides: true, kinds_not_passed: ['Turnover'], also_read: [], _matcher_said: verdict })
  const pq = (c, hint) => ({ data: normaliseEvidence({ state: 'done', result: { run_id: 'r', checked_at: '', freshness: 'current', counts: { person: 1 },
    criteria: { 'PQ-1': hint ? { ...c, hint } : c }, new_ids: [] } }), error: '', starting: false, start: () => {} })

  it('tag, detail and summary show A person decides and the papers, never Meets or Does Not Meet', () => {
    const e = pq(crit('Meets'))
    const row = { id: 'PQ-1', stage: 'bid' }
    const detail = renderToStaticMarkup(<EvidenceDetail ev={e} row={row} />)
    for (const s of ['A person decides', 'The app may not yet decide this kind of condition (Turnover)', 'CA Certificate', 'View document']) expect(detail).toContain(s)
    expect(detail).not.toMatch(ANSWER)
    expect(detail.match(/may not yet decide this kind of condition/g)).toHaveLength(1) // said once, in its own box
    expect(detail).toContain('What was found: average 80 crore')
    expect(renderToStaticMarkup(<EvidenceTag ev={e} row={row} />)).not.toMatch(/Suggested: (?:Meets|Does not meet|Partly meets)/)
    const summary = renderToStaticMarkup(<EvidenceSummary ev={e} />)
    expect(summary).toContain('<strong>1</strong> a person decides')
    for (const zero of ['meets', 'partly meets', 'does not meet']) expect(summary).not.toContain(`<strong>0</strong> ${zero}`) // no zero answers while a person decides
  })

  it('the summary never lists zero answers: all rows hidden after a changed date, or only declarations judged', () => {
    const summaryOf = (counts, criteria = {}) => renderToStaticMarkup(<EvidenceSummary ev={{ data: normaliseEvidence({ state: 'done',
      result: { run_id: 'r', checked_at: '', freshness: 'outdated', counts, criteria, new_ids: [] } }), error: '', starting: false, start: () => {} }} />)
    const zeroAnswers = /<strong>0<\/strong> (?:meets|partly meets|does not meet)/
    const hidden = summaryOf({}, { 'PQ-1': { link: 'changed', shown: false } })
    expect(hidden).not.toMatch(zeroAnswers)
    expect(hidden).not.toContain('ev-counts') // nothing left to count: no list
    expect(hidden).toContain('The tender changed after this check')
    const declarations = summaryOf({ declaration: 9 })
    expect(declarations).not.toMatch(zeroAnswers)
    expect(declarations).toContain('<strong>9</strong> you declare this')
    expect(summaryOf({ meets: 2, person: 1 })).toContain('<strong>2</strong> meets') // a kind that opens later shows its count
  })

  it('the hint shows only when the server sends it (its setting is off by default), and is never an answer', () => {
    const row = { id: 'PQ-1', stage: 'bid' }
    expect(renderToStaticMarkup(<EvidenceDetail ev={pq(crit('Meets'))} row={row} />)).not.toContain('please confirm')
    const withHint = renderToStaticMarkup(<EvidenceDetail ev={pq(crit('Meets'), 'All parts found, please confirm.')} row={row} />)
    expect(withHint).toContain('All parts found, please confirm.')
    expect(withHint).not.toMatch(ANSWER)
  })
})

describe('extraction warnings stored on the job', () => {
  it('shows them at the top and puts the note on every suggestion, in both sections', async () => {
    const { ReadWarnings } = await import('../sections/EvidenceCheck.jsx')
    const t = te({ ...payload({ 'TQ-1': { ...closedRow(), read_note: 'The tender may not have been read completely.' } }), extraction_warnings: ['Corrigendum 2 not fully read'] })
    expect(t.data.extractionWarnings).toEqual(['Corrigendum 2 not fully read'])
    const box = renderToStaticMarkup(<ReadWarnings warnings={t.data.extractionWarnings} />)
    expect(box).toContain('The tender may not have been read completely')
    expect(box).toContain('Corrigendum 2 not fully read')
    expect(renderToStaticMarkup(<ReadWarnings warnings={[]} />)).toBe('')
    expect(renderToStaticMarkup(<TechnicalDetail te={t} node={leaf('TQ-1')} />)).toContain('The tender may not have been read completely.')
    const pqData = normaliseEvidence({ state: 'done', extraction_warnings: ['Text cut'], result: { run_id: 'r', freshness: 'current', counts: {}, new_ids: [],
      criteria: { 'PQ-1': { link: 'unchanged', shown: true, verdict: 'Unable to Verify', basis: 'evidence', parts: [], evidence: [], read_note: 'The tender may not have been read completely.' } } } })
    expect(pqData.extractionWarnings).toEqual(['Text cut'])
    const detail = renderToStaticMarkup(<EvidenceDetail ev={{ data: pqData, error: '', starting: false, start: () => {} }} row={{ id: 'PQ-1', stage: 'bid' }} />)
    expect(detail).toContain('The tender may not have been read completely.')
  })
})
