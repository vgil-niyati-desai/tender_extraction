import { describe, expect, it } from 'vitest'
import diprl from './fixtures/diprl-pmu-rubric.json'
import { buildView } from '../lib/adapter.js'
import {
  attentionItems, deadlineState, estimatedScore, groupName, hardestThresholds, keyThresholds, placePoints,
  referencedSection, sectionRefs, stillOpen,
} from '../lib/bid.js'
import { walk } from '../lib/tqTree.js'

const view = buildView(diprl)
const NOW = new Date('2026-12-21T10:00:00+05:30')

describe('bid helpers on the DIPRL tender', () => {
  it('lists the bid-stage thresholds as amended, hardest first', () => {
    const t = keyThresholds(view)
    expect(t.map((x) => x.kind)).toEqual(['turnover', 'experience_years', 'similar_work', 'jv'])
    expect(t[0]).toMatchObject({ id: 'PQ-3', amended: true })
    expect(t[0].value).toContain('₹20 crore')
    expect(hardestThresholds(view).map((x) => x.id)).toEqual(['PQ-3', 'PQ-2'])
  })

  it('places every point to check on a row, an amendment or the tender, and loses none', () => {
    const p = placePoints(view)
    const placed = Object.values(p.byRow).flat().length + Object.values(p.bySubject).flat().length + p.tender.length
    expect(placed).toBe(p.all.length)
    expect(p.unclearCount).toBe(view.review.ambiguities.length)
    expect(p.readCount).toBe(view.review.items.length)
    expect(p.byRow['PQ-3']?.length).toBeGreaterThan(0)
  })

  it('knows the deadline has passed and flags the opening date', () => {
    expect(deadlineState(view.meta, NOW)).toMatchObject({ known: true, closed: true })
    const keys = attentionItems(view, null, NOW).map((a) => a.key)
    expect(keys).toEqual(['deadline', 'opening', 'amendments', 'unclear', 'read'])
  })

  it('estimates the technical score from self-scores against the minimum', () => {
    expect(estimatedScore(view, null)).toMatchObject({ score: 0, max: 100, min: 60, scored: 0, unscored: 11, verdict: 'none' })
    const desk = { scores: { 'TQ-1': { marks: 10 }, 'TQ-2': { marks: 20 }, 'TQ-11': { marks: 25 } } }
    expect(estimatedScore(view, desk)).toMatchObject({ score: 55, scored: 3, unscored: 8, verdict: 'short_so_far' })
    expect(stillOpen(view, desk, NOW).map((x) => x.key)).toContain('below_min')
  })

  it('names technical groups from the printed title or the children, never "Criterion B"', () => {
    const names = []
    walk(view.technical.tree, (n) => { if (n.kind === 'group') names.push(groupName(n)) })
    expect(names).toEqual(['Experience (B1–B3)', 'Team CVs/Credential (C1–C6)'])
  })

  it('finds the page of a referenced section when an extracted clause starts there', () => {
    expect(referencedSection('Data Analyst: 4 Marks. [Detailed qualification and experience as per Section 2.3]')).toBe('2.3')
    const refs = sectionRefs(view, '2.3')
    expect(refs[0]).toMatchObject({ file: 'RFP_v2_revised_July2026_TechnicalDocument.pdf', page: 8 })
    expect(refs[1]).toMatchObject({ file: 'Corrigendum_postprebid_PMUDateExtend.pdf', page: 1 })
    expect(sectionRefs(view, '9.9')).toEqual([])
  })
})

describe('bid helpers on an empty rubric', () => {
  it('do not crash and return nothing to show', () => {
    const v = buildView({})
    expect(keyThresholds(v)).toEqual([])
    expect(placePoints(v).all).toEqual([])
    expect(estimatedScore(v, null).hasTechnical).toBe(false)
    expect(deadlineState(v.meta).known).toBe(false)
  })
})
