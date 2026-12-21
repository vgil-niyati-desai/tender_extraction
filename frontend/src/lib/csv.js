// CSV exports of what the screens show (Excel-friendly: BOM, CRLF, quoted cells).
import { fmtNum, stageLabel } from './format.js'
import { refLabel } from './sources.js'
import { walk } from './tqTree.js'

function cell(v) {
  const s = v === null || v === undefined ? '' : String(v)
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

export function toCsv(rows) {
  return `﻿${rows.map((r) => r.map(cell).join(',')).join('\r\n')}\r\n`
}

export function eligibilityCsv(view) {
  const out = [['ID', 'Sl', 'Stage', 'Category', 'Title', 'Requirement', 'Threshold', 'Evidence to submit', 'Source', 'Check', 'Review reasons', 'Amended by', 'Original requirement']]
  for (const r of view.eligibility.rows) {
    out.push([r.id, r.serial, stageLabel(r.stage), r.category, r.title, r.requirement, r.rule || r.derived.map((d) => d.text).join('; '),
      r.evidence, r.refs.map((x) => refLabel(x)).join('; '), r.confidence.status, r.confidence.reasons.join('; '), r.amendedBy,
      r.requirementBefore])
  }
  return toCsv(out)
}

export function technicalCsv(view) {
  const out = [['Level', 'Sl', 'ID', 'Criterion', 'Marks', 'Sub-criteria sum', 'Mismatch', 'Assessed by', 'Slabs', 'Description', 'Source', 'Check']]
  walk(view.technical.tree, (n, depth) => {
    const d = n.detail
    out.push([depth, n.serial, n.id || '', n.title, fmtNum(n.effective), n.childSum === null ? '' : fmtNum(n.childSum),
      n.mismatch ? `sub-criteria ${fmtNum(n.mismatch.childSum)} vs ${fmtNum(n.mismatch.stated)}` : '', d?.mode || '',
      d ? d.slabs.map((s) => `${s.label}: ${fmtNum(s.marks)}`).join('; ') : '', d?.description || '',
      d ? d.refs.map((x) => refLabel(x)).join('; ') : '', d?.confidence.status || ''])
  })
  out.push(['', '', '', 'Total', fmtNum(view.technical.totals.computed), '', view.technical.totals.totalMismatch ? `stated ${fmtNum(view.technical.totals.stated)}` : '', '', '', '', '', ''])
  return toCsv(out)
}

export function amendmentsCsv(view) {
  const out = [['Item', 'Document order', 'Document', 'Clause', 'Before', 'After', 'Impact', 'Page', 'Check']]
  for (const s of view.amendments.subjects) {
    for (const st of s.steps) out.push([s.title, `A${st.doc}`, st.file, st.clause, st.before ?? '(new)', st.after, st.impact, st.page, st.confidence?.status || ''])
  }
  return toCsv(out)
}

export function downloadCsv(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
