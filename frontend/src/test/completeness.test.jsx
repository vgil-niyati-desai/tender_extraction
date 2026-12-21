// Completeness check: every eligibility row, every technical row (criterion and sub-criterion) and every amendment
// change in rubric.json must be rendered by the analysis screens. The full analysis is rendered (print view: every
// section, every stage, every row expanded) and items are counted by their data-item / data-step markers.
//
//   npm test                                   -> the example tender fixture
//   RUBRIC_FILES=a.json:b.json npm run check:completeness   -> any rubric outputs (prints a table)
import fs from 'node:fs'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import Analysis from '../Analysis.jsx'
import { expectedItems } from '../lib/adapter.js'
import diprl from './fixtures/diprl-pmu-rubric.json'

function rendered(html) {
  const ids = (attr, prefix) => new Set([...html.matchAll(new RegExp(`${attr}="${prefix}:([^"]+)"`, 'g'))].map((m) => m[1]))
  return { pq: ids('data-item', 'pq'), tq: ids('data-item', 'tq'), changes: ids('data-item', 'chg'), steps: ids('data-step', 'chg') }
}

export function check(rubric) {
  const html = renderToStaticMarkup(
    <Analysis jobId="00000000-0000-0000-0000-000000000000" job={{ status: 'complete', report_available: true }}
      rubric={rubric} printAll files={{ files: [] }} />,
  )
  const want = expectedItems(rubric)
  const got = rendered(html)
  const missing = {
    pq: want.pq.filter((id) => !got.pq.has(id)),
    tq: want.tq.filter((id) => !got.tq.has(id)),
    changesByDocument: want.changes.map((k) => k.slice(4)).filter((i) => !got.changes.has(i)),
    changesInHistory: want.changes.map((k) => k.slice(4)).filter((i) => !got.steps.has(i)),
  }
  return {
    counts: {
      pq: [want.pq.length, got.pq.size], tq: [want.tq.length, got.tq.size], tqWithMarks: [want.tqWithMarks.length, want.tqWithMarks.filter((id) => got.tq.has(id)).length],
      changes: [want.changes.length, got.changes.size], historySteps: [want.changes.length, got.steps.size],
      ambiguities: [want.ambiguities, (html.match(/<li><div class="amb-head">/g) || []).length],
    },
    missing,
    duplicateIds: want.pq.length !== new Set(want.pq).size || want.tq.length !== new Set(want.tq).size,
  }
}

describe('completeness: nothing in rubric.json is dropped by the screens', () => {
  it('renders every row and change of the example tender', () => {
    const r = check(diprl)
    expect(r.missing).toEqual({ pq: [], tq: [], changesByDocument: [], changesInHistory: [] })
    expect(r.counts).toEqual({ pq: [26, 26], tq: [11, 11], tqWithMarks: [11, 11], changes: [11, 11], historySteps: [11, 11], ambiguities: [6, 6] })
  })

  it('renders an empty rubric without crashing', () => {
    expect(check({}).counts.pq).toEqual([0, 0])
  })

  const files = (process.env.RUBRIC_FILES || '').split(':').filter(Boolean)
  for (const file of files) {
    it(`renders every row and change of ${file}`, () => {
      const rubric = JSON.parse(fs.readFileSync(file, 'utf8'))
      const r = check(rubric)
      const name = file.split('/').slice(-2, -1)[0] || file
      const fmt = ([a, b]) => `${b}/${a}`
      console.log(`${name.padEnd(48)} pq ${fmt(r.counts.pq).padEnd(7)} tq ${fmt(r.counts.tq).padEnd(7)} tq-marks ${fmt(r.counts.tqWithMarks).padEnd(7)} changes ${fmt(r.counts.changes).padEnd(7)} history ${fmt(r.counts.historySteps).padEnd(7)} ambiguities ${fmt(r.counts.ambiguities)}`)
      expect(r.missing).toEqual({ pq: [], tq: [], changesByDocument: [], changesInHistory: [] })
    })
  }
})
