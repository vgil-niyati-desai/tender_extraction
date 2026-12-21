import { describe, expect, it } from 'vitest'
import diprl from './fixtures/diprl-pmu-rubric.json'
import { buildView, expectedItems, openingDateCheck } from '../lib/adapter.js'
import { buildAmendments } from '../lib/amendments.js'
import { computeReadiness, effectiveStage, stageBadge } from '../lib/desk.js'
import { refCode, refTitle } from '../lib/docs.js'
import { amountHint, dateKey, figuresIn, formatRule, sameDate } from '../lib/format.js'
import { parseRef, rowRefs } from '../lib/sources.js'
import { buildTree, segments, summarise, walk } from '../lib/tqTree.js'

const tq = (id, sl, marks, extra = {}) => ({ id, rfp_sl_no: sl, title: `T ${id}`, max_marks: marks, ...extra })

describe('example tender: DIPRL Haryana PMU (QCBS, pre-bid replies + corrigendum)', () => {
  const view = buildView(diprl, { status: 'complete' })

  it('keeps every eligibility row, split by stage', () => {
    expect(view.eligibility.rows).toHaveLength(26)
    expect(view.eligibility.stageCounts).toMatchObject({ bid: 7, submission: 16, price_bid: 2, later_stage: 1 })
    const turnover = view.eligibility.rows.find((r) => r.id === 'PQ-3')
    expect(turnover.rule).toBe('Annual turnover ≥ ₹20 crore · 2022-23, 2023-24, 2024-25')
    expect(turnover.group).toBe('financial')
    expect(turnover.subject).toBeTruthy()
    expect(turnover.confidence).toEqual({ status: 'review', reasons: ['amendment_text_not_found'] })
    expect(turnover.refs[0]).toMatchObject({ file: 'RFP_v2_revised_July2026_TechnicalDocument.pdf', page: 12 })
  })

  it('builds the technical tree with groups that roll up to the stated total', () => {
    const { tree, totals } = view.technical
    expect(tree.map((n) => [n.serial, n.effective])).toEqual([['A', 10], ['B', 35], ['C', 25], ['D', 30]])
    expect(totals).toMatchObject({ computed: 100, stated: 100, totalMismatch: false, criteria: 4, leaves: 11 })
    const cvs = tree.find((n) => n.serial === 'C')
    expect(cvs.title).toBe('Team CVs/Credential')
    expect(cvs.children.map((c) => c.title)).toEqual(['Team Leader', 'Research Analyst', 'Data Analyst', 'Software Developer',
      'Strategist/ Planning & Execution Consultant', 'Feature Writer/ Content Manager'])
    const ids = []
    walk(tree, (n) => n.row && ids.push(n.id))
    expect(ids.sort()).toEqual(diprl.tq_criteria.map((r) => r.id).sort())
  })

  it('lists key personnel with the qualification rows that name them', () => {
    const roles = view.technical.personnel.roles
    expect(roles.map((r) => r.role)).toContain('Team Leader')
    expect(roles.find((r) => r.role === 'Team Leader')).toMatchObject({ marks: 5 })
    expect(roles.find((r) => r.role === 'Team Leader').required.length).toBeGreaterThan(0)
  })

  it('joins the same change stated by two documents into one history', () => {
    const am = view.amendments
    expect(am.docs.map((d) => [d.file, d.role, d.changes.length])).toEqual([
      ['Corrigendum_postprebid_PMUDateExtend.pdf', 'amendment', 5],
      ['PreBid_Query_Responses.pdf', 'prebid_replies', 6],
      ['eProc_Tendernotice_1.pdf', 'notice', 0],
    ])
    expect(am.changes).toHaveLength(11)
    expect(new Set(am.changes.map((c) => c.subject)).size).toBe(am.subjects.length)
    const deadline = am.subjects.find((s) => s.dateKind === 'submission')
    expect(deadline).toMatchObject({ original: '06 Aug 2026, 3:00 PM', current: '12 Aug 2026, 3:00 PM', metaCurrent: '12 Aug 2026, 3:00 PM' })
    expect(deadline.steps.map((s) => [s.doc, s.confirms])).toEqual([[1, false], [2, true]])
    const turnover = am.subjects.find((s) => s.rowId === 'PQ-3')
    expect(turnover).toMatchObject({ original: 'minimum annual turnover of INR 50 crore', current: 'minimum annual turnover of INR 20 crore' })
    expect(am.byMeta.final_submission_date).toBe(deadline.id)
  })

  it('shows the amended deadline with its original and the review items with their targets', () => {
    const deadline = view.dates.find((d) => d.key === 'final_submission_date')
    expect(deadline).toMatchObject({ value: '12 Aug 2026, 3:00 PM', original: '06 Aug 2026, 3:00 PM', amended: true })
    expect(view.fees.find((f) => f.key === 'emd_amount')).toMatchObject({ value: 'INR 1,00,000/-', hint: '₹1 lakh' })
    expect(view.review.items.map((i) => i.target?.section)).toEqual(['eligibility', 'eligibility', 'amendments'])
    expect(view.review.ambiguities).toHaveLength(6)
  })

  it('expects every row and change for the completeness check', () => {
    const e = expectedItems(diprl)
    expect([e.pq.length, e.tq.length, e.tqWithMarks.length, e.changes.length]).toEqual([26, 11, 11, 11])
  })
})

describe('missing and partial rubrics', () => {
  it('builds a full view from an empty object, null and wrong types', () => {
    for (const rubric of [{}, null, undefined, { tender_meta: null, pq_criteria: null, tq_criteria: 'x', corrigenda_changes: {} },
      { pq_criteria: [null, 3, 'x'], tq_criteria: [null], validation: { warnings: 'no' }, confidence_summary: { review_items: [null] } }]) {
      const v = buildView(rubric)
      expect(v.title).toBe('Untitled tender')
      expect(v.eligibility.rows).toEqual([])
      expect(v.technical.tree).toEqual([])
      expect(v.technical.totals.computed).toBe(0)
      expect(v.amendments.subjects).toEqual([])
      expect(v.review.items).toEqual([])
    }
  })

  it('handles an L1 works rubric with no technical rows and no amendments', () => {
    const v = buildView({
      tender_meta: { title: 'Road widening', emd_amount: 'Rs. 2,50,000', final_submission_date: '10.01.2027', original_submission_date: '10.01.2027' },
      evaluation_method: { type: 'L1', total_technical_marks: null },
      pq_criteria: [{ id: 'PQ-1', title: 'Similar work', requirement: 'Completed 3 similar works of 40% of estimated cost in last 7 years', category: 'experience_similar_works' }],
    })
    expect(v.eligibility.rows[0]).toMatchObject({ stage: 'bid', group: 'experience', figures: ['40%', '7 years'] })
    expect(v.technical.rows).toBe(0)
    expect(v.technical.totals.stated).toBe(null)
    expect(v.dates[0]).toMatchObject({ amended: false })
    expect(v.fees[0].hint).toBe('₹2.5 lakh')
    expect(v.amendments.docs).toEqual([])
  })

  it('keeps fields it does not lay out in an extra list', () => {
    const v = buildView({ pq_criteria: [{ id: 'PQ-1', requirement: 'x', new_field_from_v3: 'kept' }], tender_meta: { surprise: { a: 1 } } })
    expect(v.eligibility.rows[0].extra).toEqual([['new_field_from_v3', 'kept']])
    expect(v.overview.otherMeta).toEqual([['surprise', { a: 1 }]])
  })
})

describe('technical tree', () => {
  it('reads serial paths', () => {
    expect(segments('3(a)(A)')).toEqual(['3', 'a', 'A'])
    expect(segments('III.1.a')).toEqual(['III', '1', 'a'])
    expect(segments('B1')).toEqual(['B', '1'])
    expect(segments('ii-a')).toEqual(['ii', 'a'])
    expect(segments('Sl. 4.v')).toEqual(['4', 'v'])
  })

  it('flags a parent whose sub-criteria do not add up, but counts the parent once', () => {
    const tree = buildTree([tq('TQ-1', '1', 20), tq('TQ-2', '2', 10), tq('TQ-3', '3', 70),
      tq('TQ-3a', '3(a)', 42), tq('TQ-3b', '3(b)', 58)])
    const s = summarise(tree, 100)
    expect(s).toMatchObject({ computed: 100, totalMismatch: false })
    expect(s.mismatches).toEqual([expect.objectContaining({ serial: '3', childSum: 100, stated: 70 })])
  })

  it('uses an is_group header and its group_max', () => {
    const tree = buildTree([tq('TQ-5', '5', 0, { is_group: true, group_max: 25, title: 'Key Personnel' }), tq('TQ-7', '5.1', 5),
      tq('TQ-8', '5.2', 8), tq('TQ-9', '5', 12, { sub_no: '5.3' })])
    expect(tree).toHaveLength(1)
    expect(tree[0]).toMatchObject({ kind: 'group', title: 'Key Personnel', stated: 25, childSum: 25, mismatch: null })
  })

  it('groups rows sharing a serial and collapses single-child synthetic levels', () => {
    const tree = buildTree([tq('TQ-1', 'I.1', 3), tq('TQ-2', 'III.3', 2, { title: 'Citizen Support: Updates' }),
      tq('TQ-3', 'III.3', 3, { title: 'Citizen Support: Chat' })])
    expect(tree.map((n) => n.serial)).toEqual(['I.1', 'III.3'])
    expect(tree[1]).toMatchObject({ title: 'Citizen Support', effective: 5 })
    expect(tree[1].children.map((c) => c.title)).toEqual(['Updates', 'Chat'])
  })

  it('treats qualitative rows as unscored and flags a total that does not match', () => {
    const tree = buildTree([tq('TQ-1', '1', 50), tq('TQ-2', '2', 10, { qualitative: true })])
    expect(summarise(tree, 100)).toMatchObject({ computed: 50, totalMismatch: true })
  })
})

describe('amendment grouping', () => {
  it('chains successive changes and keeps unrelated ones apart', () => {
    const am = buildAmendments({
      tender_meta: { original_submission_date: '01.02.2027', final_submission_date: '20.02.2027' },
      validation: { amendment_order: [{ file: 'C1.pdf' }, { file: 'C2.pdf' }] },
      corrigenda_changes: [
        { source_file: 'C1.pdf', clause_ref: 'Last date of submission', before: '01.02.2027', after: '10.02.2027', impact: 'date' },
        { source_file: 'C2.pdf', clause_ref: 'Bid due date', before: '10.02.2027', after: '20.02.2027', impact: 'date' },
        { source_file: 'C1.pdf', clause_ref: 'Clause 4.2', before: 'Average turnover of Rs 5 crore in last three years', after: 'Average turnover of Rs 3 crore in last three years', impact: 'eligibility' },
        { source_file: 'C2.pdf', clause_ref: 'Clause 4.2', before: 'Average turnover of Rs 3 crore in last three years', after: 'Average turnover of Rs 2 crore in last three years', impact: 'eligibility' },
        { source_file: 'C2.pdf', clause_ref: 'Annexure 9', before: null, after: 'New form for MSE declaration added', impact: 'form' },
      ],
    })
    expect(am.subjects).toHaveLength(3)
    const dates = am.subjects[0]
    expect(dates).toMatchObject({ dateKind: 'submission', original: '01.02.2027', current: '20.02.2027', metaDiffers: false })
    const turnover = am.subjects.find((s) => s.clause === 'Clause 4.2')
    expect(turnover.steps.map((s) => s.doc)).toEqual([1, 2])
    expect(turnover.current).toBe('Average turnover of Rs 2 crore in last three years')
    expect(am.subjects.find((s) => s.added)).toMatchObject({ original: null, current: 'New form for MSE declaration added' })
  })

  it('names changes whose document is not in the amendment order', () => {
    const am = buildAmendments({ corrigenda_changes: [{ clause_ref: 'x', before: 'a', after: 'b' }] })
    expect(am.docs.map((d) => d.label)).toEqual(['Unattributed'])
    expect(am.changes[0].subject).toBe('s1')
  })
})

describe('formatting', () => {
  it('reads printed amounts as lakh / crore', () => {
    expect(amountHint('Rs.14,00,000/-')).toBe('₹14 lakh')
    expect(amountHint('Rs. 59,81,70,489.67')).toBe('₹59.82 crore')
    expect(amountHint('INR 10,000 + GST 18%')).toBe('')
    expect(amountHint('Rs. 4.5 Lakhs')).toBe('')
    expect(amountHint('2% of Contract Value')).toBe('')
  })

  it('formats numeric rules', () => {
    expect(formatRule({ metric: 'annual_turnover', min_value: 20, unit: 'INR_Cr', years: ['2022-23'] })).toBe('Annual turnover ≥ ₹20 crore · 2022-23')
    expect(formatRule({ value_abs: 100000, unit: 'INR' })).toBe('₹1,00,000 (₹1 lakh)')
    expect(formatRule({ years: [], period_years: 7 })).toBe('over 7 years')
    expect(formatRule({ alternatives: [{ count: 3, pct_of_estimate: 20 }, { count: 1, pct_of_estimate: 50 }] }))
      .toBe('any of: 3 × 20% of estimate / 1 × 50% of estimate')
    expect(formatRule(null)).toBe('')
  })

  it('compares dates written in different formats', () => {
    expect(sameDate('12.11.26 15:00Hrs', '12 Nov 2026')).toBe(true)
    expect(sameDate('06 Aug 2026, 3:00 PM', '2026-08-06')).toBe(true)
    expect(sameDate('30/12/2026 03:00 PM', '31.12.2026')).toBe(false)
    expect(dateKey('not a date')).toBe(null)
  })

  it('pulls figures out of a requirement verbatim', () => {
    expect(figuresIn('turnover of Rs. 50 crore and 5 years of experience at 20%')).toEqual(['Rs. 50 crore', '5 years', '20%'])
  })

  it('parses page references', () => {
    expect(parseRef('02_SBD.pdf p.27')).toEqual([{ file: '02_SBD.pdf', page: 27, pageEnd: null, label: '02_SBD.pdf p.27' }])
    expect(parseRef('p.47-48', 'RFP.pdf')[0]).toMatchObject({ file: 'RFP.pdf', page: 47, pageEnd: 48 })
    expect(parseRef('p.2 vs p.3').map((r) => r.page)).toEqual([2, 3])
    expect(parseRef('')).toEqual([])
    expect(rowRefs({ rfp_page: 'p.4', source_quote: 'q' }, 'RFP.pdf')).toEqual([{ file: 'RFP.pdf', page: 4, pageEnd: null, label: 'p.4', quote: 'q' }])
  })
})

describe('redesign & bid-desk helpers', () => {
  const view = buildView(diprl, { status: 'complete' })

  it('builds short document codes and legend for DIPRL', () => {
    expect(view.docs.codeOf('RFP_v2_revised_July2026_TechnicalDocument.pdf')).toBe('RFP')
    expect(view.docs.codeOf('Corrigendum_postprebid_PMUDateExtend.pdf')).toBe('A1')
    expect(view.docs.codeOf('PreBid_Query_Responses.pdf')).toBe('A2')
    expect(view.docs.codeOf('eProc_Tendernotice_1.pdf')).toBe('N1')
    expect(refCode({ file: 'RFP_v2_revised_July2026_TechnicalDocument.pdf', page: 12 }, view.docs)).toBe('RFP p.12')
    expect(refCode({ file: 'Corrigendum_postprebid_PMUDateExtend.pdf', page: 1 }, view.docs)).toBe('A1 p.1')
    expect(refTitle({ file: 'Corrigendum_postprebid_PMUDateExtend.pdf', page: 1 }, view.docs)).toBe('Corrigendum_postprebid_PMUDateExtend.pdf, page 1')
  })

  it('separates current applicable turnover (20 Cr) from superseded original wording (50 Cr)', () => {
    const turnover = view.eligibility.rows.find((r) => r.id === 'PQ-3')
    expect(turnover.currentRequirement).toContain('INR 20 crore')
    expect(turnover.currentRequirement).not.toContain('INR 50 crore')
    expect(turnover.originalRequirement).toContain('INR 50 crore')
    expect(turnover.partsSuperseded.length).toBeGreaterThan(0)
  })

  it('flags bid opening date earlier than amended submission deadline and duplicate processing fee', () => {
    const open = view.dates.find((d) => d.key === 'final_bid_open_date')
    expect(open.verifyNote).toContain('Not revised by the amendments')
    expect(open.display).toBe('07 Aug 2026, 3:00 PM (original date)')
    const pfee = view.fees.find((f) => f.key === 'tender_processing_fee')
    expect(pfee.possibleDuplicate).toBe(true)
    expect(pfee.note).toContain('Same amount as the tender fee')
  })

  it('numbers repeated technical sub-criteria C1..C6 and enriches review items with readable titles', () => {
    const cvs = view.technical.tree.find((n) => n.serial === 'C')
    expect(cvs.children.map((c) => c.serial)).toEqual(['C1', 'C2', 'C3', 'C4', 'C5', 'C6'])
    const rv0 = view.review.items[0]
    expect(rv0.title).toBe('Annual Turnover')
    expect(rv0.refs.length).toBeGreaterThan(0)
  })

  it('computes pipeline stages, blockers and technical self-score readiness', () => {
    expect(effectiveStage({ stage: 'screening', criteria: {}, scores: {}, audit_entries: 0 })).toBe('new')
    expect(effectiveStage({ stage: 'screening', criteria: { meets: 1, not_met: 0, need_doc: 0 }, scored: 0, audit_entries: 1 })).toBe('screening')
    expect(effectiveStage({ stage: 'decided', decision: { value: 'no_bid', reason: 'Turnover too high' } })).toBe('discarded')
    expect(stageBadge({ stage: 'decided', decision: { value: 'no_bid' } })).toEqual({ label: 'No-bid', tone: 'bad' })
    expect(stageBadge({ stage: 'result', result: { value: 'won' } })).toEqual({ label: 'Won', tone: 'ok' })

    const desk = {
      stage: 'screening',
      criteria: {
        'PQ-1': { status: 'meets', note: 'Registered', by: 'Asha' },
        'PQ-3': { status: 'need_doc', note: 'Need CA certificate', by: 'Asha' },
      },
      scores: {
        'TQ-1': { marks: 8 },
        'TQ-2': { marks: 30 },
        'TQ-11': { marks: 25 },
      },
    }
    const r = computeReadiness(view, desk)
    expect(r.eligibility).toMatchObject({ total: 7, checked: 2, meets: 1, needDoc: 1, notMet: 0, unchecked: 5 })
    expect(r.blockers).toHaveLength(1)
    expect(r.blockers[0].row.id).toBe('PQ-3')
    expect(r.technical).toMatchObject({ selfScore: 63, scoredCount: 3, minTech: 60, meetsMin: true })
  })
})

describe('openingDateCheck: bid opening vs the (amended) submission deadline', () => {
  const meta = (os, fs, oo, fo) => ({ original_submission_date: os, final_submission_date: fs, original_bid_open_date: oo, final_bid_open_date: fo })

  it('flags DIPRL: deadline moved to 12 Aug, opening left at 07 Aug', () => {
    const c = openingDateCheck(meta('06 Aug 2026, 3:00 PM', '12 Aug 2026, 3:00 PM', '07 Aug 2026, 3:00 PM', null))
    expect(c).toMatchObject({ flag: true, reason: 'deadline_moved', isOriginal: true, effective: '07 Aug 2026, 3:00 PM' })
    expect(c.note).toContain('12 Aug 2026, 3:00 PM')
  })

  it('flags HMSCL: date-only values, deadline extended to 02.09.2026', () => {
    expect(openingDateCheck(meta('29.07.2026', '02.09.2026', '29.07.2026', null))).toMatchObject({ flag: true, reason: 'deadline_moved' })
  })

  it('flags OCAC: dotted P.M. times, deadline extended to 28.12.2026', () => {
    expect(openingDateCheck(meta('21.11.2026 03:00 P.M.', '28.12.2026 04:00 PM', '21.11.2026 04:00 PM', null))).toMatchObject({ flag: true, reason: 'deadline_moved' })
  })

  it('does not flag PHED: deadline extended and the opening revised after it', () => {
    const c = openingDateCheck(meta('13.10.26 17:00Hrs', '12.11.26 15:00Hrs', '13.10.2026', '13.11.26 17:00Hrs'))
    expect(c).toMatchObject({ flag: false, isOriginal: false, effective: '13.11.26 17:00Hrs' })
  })

  it('does not flag an unamended tender whose opening follows the deadline', () => {
    expect(openingDateCheck(meta(null, '21.12.2026 15:00 Hrs', null, '22.12.2026 11:00 Hrs')).flag).toBe(false)
  })

  it('flags an opening before the deadline even without amendments, and compares time on the same day', () => {
    expect(openingDateCheck(meta(null, '21.12.2026 3:00 PM', null, '21.12.2026 11:00 AM'))).toMatchObject({ flag: true, reason: 'before_deadline' })
    expect(openingDateCheck(meta(null, '21.12.2026 11:00 AM', null, '21.12.2026 3:30 PM')).flag).toBe(false)
  })

  it('shows the note in the view model next to Bid opening', () => {
    const v = buildView({ tender_meta: meta('06 Aug 2026, 3:00 PM', '12 Aug 2026, 3:00 PM', '07 Aug 2026, 3:00 PM', null) })
    const open = v.dates.find((d) => d.key === 'final_bid_open_date')
    expect(open.display).toBe('07 Aug 2026, 3:00 PM (original date)')
    expect(open.verifyNote).toMatch(/^Not revised by the amendments/)
  })
})
