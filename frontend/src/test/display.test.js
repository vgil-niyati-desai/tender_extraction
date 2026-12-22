import { describe, expect, it } from 'vitest'
import { changeLine, factShort, normaliseDisplay, pqText, shortRule, tenderShort, tqText } from '../lib/display.js'

describe('display text with deterministic fallbacks', () => {
  const row = { id: 'PQ-3', index: 2, title: 'Annual Turnover', ruleRaw: { metric: 'annual_turnover', min_value: 20, unit: 'INR_Cr', years: ['2022-23', '2023-24'] } }

  it('uses LLMThing text when present', () => {
    const d = normaliseDisplay({ version: 1, pq: { 'PQ-3': { headline: 'Average annual turnover – ₹20 crore', value_short: '₹20 Cr', summary: 'Turnover of at least ₹20 crore in each of the last three years.' } } })
    expect(pqText(d, row)).toMatchObject({ headline: 'Average annual turnover – ₹20 crore', valueShort: '₹20 Cr', generated: true })
  })

  it('falls back to the title and the key figure without year lists', () => {
    expect(pqText(null, row)).toMatchObject({ headline: 'Annual Turnover', valueShort: '≥ ₹20 crore', summary: '', generated: false })
    expect(shortRule({ min_value: 8, unit: 'years' })).toBe('≥ 8 years')
    expect(shortRule({ value_abs: 100000, unit: 'INR' })).toBe('₹1 lakh')
    expect(shortRule({ min_value: 40, unit: 'percent of contract value' })).toBe('≥ 40% of contract value')
    expect(shortRule({ min_value: 25, unit: 'percent' })).toBe('≥ 25%')
  })

  it('ignores a stale or missing display, and a field the guard nulled', () => {
    expect(normaliseDisplay({ version: 1, stale: true })).toBeNull()
    expect(normaliseDisplay(null)).toBeNull()
    const d = normaliseDisplay({ version: 1, tq: { 'TQ-1': { headline: null } }, facts: { emd_amount: { value_short: '' } } })
    expect(tqText(d, { id: 'TQ-1', title: 'Financial capability' }).headline).toBe('Financial capability')
    expect(factShort(d, 'emd_amount', 'INR 1,00,000/-')).toBe('INR 1,00,000/-')
  })

  it('shortens changes and tender names', () => {
    expect(changeLine(null, { idx: 0, before: '06 Aug 2026, 3:00 PM', after: '12 Aug 2026, 3:00 PM' })).toBe('06 Aug 2026, 3:00 PM → 12 Aug 2026, 3:00 PM')
    expect(tenderShort({ tender: { title_short: 'DIPRL PMU' } }, 'Long title', 'Directorate')).toEqual({ title: 'DIPRL PMU', authority: 'Directorate' })
  })
})
