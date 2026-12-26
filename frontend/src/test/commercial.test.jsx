import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import Analysis, { SECTIONS } from '../Analysis.jsx'
import { AnalysisContext } from '../components/ui.jsx'
import { CommercialTerms } from '../sections/Commercial.jsx'
import { PriceSheet } from '../sections/FinancialBid.jsx'
import diprl from './fixtures/diprl-pmu-rubric.json'
import { buildView } from '../lib/adapter.js'
import { computeReadiness } from '../lib/desk.js'
import Technical from '../sections/Technical.jsx'
import Decision from '../sections/Decision.jsx'
import { TERM_GROUPS, countFlags, gapsOf, groupTerms } from '../lib/commercial.js'

const block = (more) => ({ state: 'found', complete: true, warnings: [], counts: { pages: 9, pages_answered: 9, pages_blank: 0 }, ...more })
const status = (more) => ({ commercial_terms: block(more), price_schedule: block(more), price_rules: block(more) })
const term = (id, topic, flag, more) => ({ id, topic, flag, text: `clause ${id}`, file: 'rfp.pdf', page: 3, reasons: [`why ${id}`], limit_confirmed: null, ...more })
const DATA = {
  read: true, status: status(), silent: { topics: ['a limit of liability'], all_pages_read: true }, profile: { version: 'x', problems: [], unconfirmed: 15 }, exemption: null, can_check_exemption: true,
  terms: [term('CT-1', 'performance_security', 'inside', { limit_confirmed: false }), term('CT-2', 'delay_damages', 'outside'), term('CT-3', 'emd_exemption', 'info'), term('CT-4', 'new_topic', 'check')],
  price_lines: [{ id: 'PL-1', item_no: '1', text: 'Core banking', quantity: '26', quantity_unit: 'Branch', file: 'rfp.pdf', page: 5 }],
  price_rules: [{ id: 'PR-1', topic: 'tax_basis', text: 'except GST', file: 'rfp.pdf', page: 19 }, { id: 'PR-2', topic: 'tax_basis', text: 'including GST', file: 'rfp.pdf', page: 39 }],
  findings: [{ kind: 'conflict', topic: 'tax_basis', text: 'The tender says two things.', rows: ['PR-1', 'PR-2'] }],
}
const html = (node) => renderToStaticMarkup(<AnalysisContext.Provider value={{ view: { overview: { methodLine: 'QCBS 70:30' }, docs: null }, openSource: () => {}, printAll: true }}>{node}</AnalysisContext.Provider>)

describe('commercial terms', () => {
  it('shows every term once, an unknown topic too, the ones to look at first', () => {
    const page = html(<CommercialTerms data={DATA} />)
    for (const t of DATA.terms) expect(page.split(`data-item="ct:${t.id}"`)).toHaveLength(2)
    expect(page.indexOf('ct:CT-2')).toBeLessThan(page.indexOf('ct:CT-1'))
    expect(groupTerms(DATA.terms).at(-1).rows[0].id).toBe('CT-4')
    expect(countFlags(DATA.terms)).toEqual({ outside: 1, check: 1, inside: 1, info: 1 })
  })

  it('never says that a term is accepted or met, and says that limits are defaults', () => {
    const page = html(<CommercialTerms data={DATA} />)
    expect(page).not.toMatch(/>\s*(?:Meets|Accepted|OK)\s*</)
    expect(page).toContain('default, to confirm') // DECISIONS 29 wording
    expect(page).toContain('15 limits are defaults')
  })

  it('shows an exemption answer of a closed kind as a decision for a person', () => {
    const exemption = { checked_at: '2026-12-24T10:00:00Z', by: 'A', answers: [{ id: 'CT-3', verdict: 'Unable to Verify', person_decides: true, explanation: 'Found: Medium.', if_not: 'Without it the EMD is paid.', evidence: [{ file_name: 'udyam.pdf', page: 1, quote: '2025-26 Medium' }], needs_review: ['Print the current certificate.'] }] }
    const page = html(<CommercialTerms data={{ ...DATA, exemption }} />)
    for (const t of ['A person decides', 'udyam.pdf, p.1', 'Print the current certificate.', 'the EMD is paid']) expect(page).toContain(t)
  })
})

describe('financial bid', () => {
  it('puts the traps before the lines, with both passages, and fills in no price', () => {
    const page = html(<PriceSheet data={DATA} />)
    expect(page.indexOf('finding:tax_basis')).toBeLessThan(page.indexOf('pl:PL-1'))
    expect(page).toContain('except GST')
    expect(page).toContain('including GST')
    expect(page).toContain('The app fills in no price.')
    expect(page).not.toMatch(/₹|<input/)
  })

  it('says that the checks do not see everything when they find nothing', () => {
    expect(html(<PriceSheet data={{ ...DATA, findings: [] }} />)).toContain('They do not see everything')
  })
})

describe('what was not read', () => {
  const gap = { complete: false, warnings: ['no answer for 1 of 9 pages: rfp.pdf p.6'], counts: { pages: 9, pages_answered: 8, pages_blank: 0 } }

  it('is said on both pages before any row', () => {
    const data = { ...DATA, status: status(gap), silent: { ...DATA.silent, all_pages_read: false } }
    for (const page of [html(<CommercialTerms data={data} />), html(<PriceSheet data={data} />)]) {
      expect(page).toContain('Not everything was read.')
      expect(page).toContain('rfp.pdf p.6')
      expect(page).toContain('8 of 9 pages read')
      expect(page.indexOf('data-gaps')).toBeLessThan(page.indexOf('data-item'))
    }
    expect(html(<CommercialTerms data={data} />)).toContain('look yourself first')
    expect(gapsOf(status(gap))).toEqual(gap.warnings)
    expect(gapsOf(status({ complete: false, warnings: [] }))).toEqual(['not complete'])
  })

  it('stays quiet when everything was read, and says when nothing was', () => {
    expect(html(<CommercialTerms data={DATA} />)).not.toContain('Not everything was read')
    expect(html(<CommercialTerms data={{ ...DATA, read: false }} />)).toContain('Analyse it again')
    expect(html(<CommercialTerms data={null} error="The terms could not be loaded (500)." />)).toContain('could not be loaded')
  })
})

it('has a plain name for every topic the extraction can give', async () => {
  const fs = await import('node:fs')
  const source = fs.readFileSync(new URL('../../../backend/app/rubric/commercial_financial.py', import.meta.url), 'utf8')
  const topics = (name) => [...source.split(`${name} = {`)[1].split('\n}')[0].matchAll(/^ {4}"(\w+)":/gm)].map((m) => m[1])
  const { RULE_LABELS } = await import('../lib/commercial.js')
  expect(topics('TERMS').filter((t) => !TERM_GROUPS.some((g) => g.topics[t]))).toEqual([])
  expect(topics('RULES').filter((t) => !RULE_LABELS[t])).toEqual([])
  expect(topics('TERMS').length).toBeGreaterThan(20)
})

it('stands inside the conditions tab, and the financial bid follows technical and team & product', () => {
  const keys = SECTIONS.map((x) => x.key)
  expect(keys).not.toContain('commercial')
  expect(keys.slice(keys.indexOf('technical'), keys.indexOf('technical') + 3)).toEqual(['technical', 'team', 'financial']) // the agreed 10-tab plan
  const page = renderToStaticMarkup(<Analysis jobId="x" job={{ status: 'complete' }} rubric={{}} printAll files={{ files: [] }} />)
  expect(page.split('id="commercial-terms"')).toHaveLength(2)
  expect(page.split('data-section="conditions"')[1].split('data-section=')[0]).toContain('id="commercial-terms"')
})

it('shows on the older term that a later corrigendum states it too, and the kind of file (review C6)', () => {
  const terms = [term('CT-1', 'performance_security', 'inside', { elsewhere: { replaced: true, rows: ['CT-2'] } }), term('CT-2', 'performance_security', 'outside', { file: 'c.pdf', file_role: 'amendment' })]
  const page = html(<CommercialTerms data={{ ...DATA, terms }} />)
  expect(page.split('A later corrigendum also speaks about this. Read it first')).toHaveLength(2)
  expect(page).toContain('Corrigendum')
  expect(html(<CommercialTerms data={{ ...DATA, terms: [{ ...terms[0], elsewhere: { replaced: false, rows: ['CT-2'] } }, terms[1]] }} />)).toContain('Settle which one counts')
})

it('says on a price rule that something could not be confirmed (review C13)', () => {
  const rule = (more) => html(<PriceSheet data={{ ...DATA, findings: [], price_rules: [{ ...DATA.price_rules[0], ...more }] }} />)
  expect(rule({ unread: true })).toContain('could not be confirmed')
  expect(rule({ unread: true, cut: true })).toContain('goes on after these words')
  expect(rule({ unread: false })).not.toMatch(/could not be confirmed|goes on after/)
})

it('shows a contradiction once at the top with both passages, and on both rows (review C28)', () => {
  const against = (id, kind = 'conflict') => ({ against: { kind, rows: [id] } })
  const terms = [term('CT-1', 'warranty', 'check', against('CT-2')), term('CT-2', 'warranty', 'outside', { page: 9, ...against('CT-1') })]
  const data = { ...DATA, terms, term_findings: [{ kind: 'conflict', topic: 'warranty', text: 'The tender says two things: 12 months; 36 months.', rows: ['CT-1', 'CT-2'] }] }
  const page = html(<CommercialTerms data={data} />)
  expect(page.indexOf('finding:warranty')).toBeLessThan(page.indexOf('ct:CT-1'))
  expect(page.split('data-against="conflict"')).toHaveLength(3)
  expect(page.split('The tender contradicts itself here')).toHaveLength(3)
  const open = html(<CommercialTerms data={{ ...data, term_findings: [], terms: terms.map((t) => ({ ...t, against: { ...t.against, kind: 'unclear' } })) }} />)
  expect(open).toContain('Check whether both apply')
  expect(open).not.toContain('contradicts itself')
  const rules = html(<PriceSheet data={{ ...DATA, price_rules: [{ ...DATA.price_rules[0], ...against('PR-2') }, { ...DATA.price_rules[1], ...against('PR-1') }] }} />)
  expect(rules.split('data-against="conflict"')).toHaveLength(3)
})

it('names the pages that speak of a subject and gave no row, each on its own tab, and not as a gap', () => {
  const look = (topic, page) => [{ topic, file: 'rfp.pdf', page, words: 'warranty Period of 1 year' }]
  const st = { ...status(), commercial_terms: block({ look: look('warranty', 37) }), price_rules: block({ look: look('bid_validity', 8) }) }
  const terms = html(<CommercialTerms data={{ ...DATA, status: st }} />)
  const prices = html(<PriceSheet data={{ ...DATA, status: st }} />)
  expect(terms).toMatch(/Pages to read yourself[\s\S]*Warranty: [\s\S]*p\.37/)
  expect(terms).not.toMatch(/p\.8\b|Not everything was read/)
  expect(prices).toMatch(/Bid validity: [\s\S]*p\.8/)
  expect(prices).not.toContain('p.37')
  expect(html(<CommercialTerms data={DATA} />)).not.toContain('Pages to read yourself')
})

it('lists lines of a table without prices apart, never as lines to quote', () => {
  const st = { ...status(), price_schedule: block({ set_aside: [{ id: 'PL-9', text: 'Database Server VM', file: 'rfp.pdf', page: 55 }] }) }
  const page = html(<PriceSheet data={{ ...DATA, status: st }} />)
  expect(page).toMatch(/1 line is not listed here[\s\S]*Database Server VM[\s\S]*p\.55/)
  expect(page).not.toContain('pl:PL-9')
  expect(html(<PriceSheet data={DATA} />)).not.toContain('not listed here')
})

it('marks a line whose table showed no price column', () => {
  const line = { ...DATA.price_lines[0], no_price_column: true }
  expect(html(<PriceSheet data={{ ...DATA, price_lines: [line] }} />)).toContain('no price column was seen')
  expect(html(<PriceSheet data={DATA} />)).not.toContain('no price column was seen')
})

it('says on the Technical and the Decision tab that a marks table was not found, never that there is none', () => {
  const { tq_criteria: _rows, ...rest } = diprl
  const tab = (method, Tab) => {
    const view = buildView({ ...rest, tq_criteria: [], evaluation_method: method })
    return renderToStaticMarkup(<AnalysisContext.Provider value={{ view, desk: {}, readiness: computeReadiness(view, {}), deskActions: {}, openSource: () => {}, sectionHref: () => '#', printAll: true }}><Tab /></AnalysisContext.Provider>)
  }
  for (const Tab of [Technical, Decision]) {
    const lost = tab({ type: 'QCBS', technical_weight: 0.7, commercial_weight: 0.3 }, Tab)
    expect(lost).toContain('The marks table was not found. Look for it in the tender.')
    expect(lost).not.toMatch(/has no technical marks|No technical scoring|eligibility and price/)
    expect(tab({ type: 'L1' }, Tab)).toMatch(/has no technical marks/)
  }
})
