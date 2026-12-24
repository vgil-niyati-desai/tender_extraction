// Contract terms and the price form of a tender, with the flags and traps the server works out (backend/app/commercial_api.py).
// A flag compares a term with VGIL's limits; it never accepts one. No price is ever filled in here.
import { useCallback, useEffect, useState } from 'react'
import { asArray, asObject, str } from './format.js'

export const FLAG = {
  outside: { label: "Outside VGIL's limit", tone: 'bad', icon: 'flag' },
  check: { label: 'A person compares', tone: 'warn', icon: 'info' },
  inside: { label: "Inside VGIL's limit", tone: 'info', icon: null },
  info: { label: 'For information', tone: 'muted', icon: null },
}
export const FINDING = {
  conflict: { label: 'The tender contradicts itself', tone: 'bad' },
  unclear: { label: 'Two figures', tone: 'warn' },
  missing: { label: 'Missing', tone: 'warn' },
  pitfall: { label: 'Easy to get wrong', tone: 'info' },
}

/** Groups in the order a bid team reads them, each topic with its plain name. */
export const TERM_GROUPS = [
  { key: 'bid', label: 'Before the bid', topics: { emd: 'EMD', emd_exemption: 'Exemption from the EMD or fee', tender_fee: 'Tender fee', integrity_pact: 'Integrity pact', insurance: 'Insurance', local_content: 'Local content' } },
  { key: 'money', label: 'Money', topics: { performance_security: 'Performance guarantee', security_timing: 'Guarantee: when it is due', security_validity: 'Guarantee: how long it is valid', retention: 'Money held back', advance_payment: 'Advance', payment_milestone: 'Payment milestone', payment_period: 'Time until payment', pay_when_paid: 'Paid only when the buyer is paid', delay_damages: 'Damages for delay' } },
  { key: 'service', label: 'Service and time', topics: { sla_uptime: 'Uptime', sla_penalty: 'Service deductions', warranty: 'Warranty', support_period: 'Support and maintenance', contract_period: 'Contract period', extension: 'Extension' } },
  { key: 'legal', label: 'Legal', topics: { liability: 'Limit of liability', indemnity: 'Indemnity', termination_convenience: 'Ended without fault', termination_default: "Ended for the bidder's fault", ip_ownership: 'Who owns the software', source_code: 'Source code', data_location: 'Where data must be', jurisdiction: 'Court and law', arbitration: 'Arbitration' } },
]
export const RULE_LABELS = {
  tax_basis: 'Taxes', bid_validity: 'Bid validity', firm_price: 'Firm prices', award_rule: 'Who wins', price_formula: 'Price score', price_basis: 'How prices are asked', evaluated_part: 'What counts in the evaluation',
  price_limit: 'Limits on the price', blank_price: 'Empty or zero prices', arithmetic: 'Which figure wins', price_envelope: 'Where prices may stand', separate_price_file: 'Price form in another file',
  reverse_auction: 'Reverse auction', stated_count: 'Numbers in the scope',
}
const FILE_ROLES = { amendment: 'Corrigendum', extension: 'Extension notice', prebid_replies: 'Replies to queries', notice: 'Tender notice', annexure_price_form: 'Price form', reprint: 'Reprint of the tender', other: 'Another file' }
export const fileRole = (r) => (r.file_role ? FILE_ROLES[r.file_role] || FILE_ROLES.other : '')
const ORDER = ['outside', 'check', 'inside', 'info']

export const refOf = (r) => ({ file: str(r.file), page: r.page || null, label: `${str(r.file)} p.${r.page}`, quote: str(r.text) })

/** Terms by group, the ones that need a look first inside each group. Unknown topics are shown, never dropped. */
export function groupTerms(terms) {
  const known = new Set(TERM_GROUPS.flatMap((g) => Object.keys(g.topics)))
  const rows = asArray(terms)
  const groups = TERM_GROUPS.map((g) => ({
    ...g, rows: rows.filter((r) => g.topics[r.topic]).map((r) => ({ ...r, name: g.topics[r.topic] })).sort((a, b) => ORDER.indexOf(a.flag) - ORDER.indexOf(b.flag)),
  }))
  const rest = rows.filter((r) => !known.has(r.topic)).map((r) => ({ ...r, name: str(r.topic) }))
  return [...groups, { key: 'other', label: 'Other', rows: rest }].filter((g) => g.rows.length)
}

export function countFlags(terms) {
  const n = { outside: 0, check: 0, inside: 0, info: 0 }
  for (const t of asArray(terms)) if (t.flag in n) n[t.flag] += 1
  return n
}

/** What was not read, in the server's words; empty only when every page was asked and answered. */
export function gapsOf(status) {
  const blocks = Object.values(asObject(status)).filter(Boolean)
  return [...new Set(blocks.flatMap((b) => (b.complete === false ? (asArray(b.warnings).length ? b.warnings : ['not complete']) : [])))]
}

/** Pages that speak of a subject and gave no row of it, by subject: [{topic, name, pages: [ref]}]. A hint for a person, no gap. */
export function lookAt(block) {
  const names = { ...Object.assign({}, ...TERM_GROUPS.map((g) => g.topics)), ...RULE_LABELS, termination: 'Ending the contract' }
  const by = {}
  for (const x of asArray(asObject(block).look)) (by[x.topic] ||= []).push(refOf({ ...x, text: x.words }))
  return Object.entries(by).map(([topic, pages]) => ({ topic, name: names[topic] || topic, pages }))
}

export function pagesRead(status) {
  const c = asObject(Object.values(asObject(status)).find((b) => b?.counts)?.counts)
  return c.pages ? `${c.pages_answered} of ${c.pages} pages read${c.pages_blank ? `, ${c.pages_blank} of them without text` : ''}` : ''
}

async function call(url, options) {
  const r = await fetch(url, options)
  const body = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(str(body.detail) || `The terms could not be loaded (${r.status}).`)
  return body
}

/** {data, error, checking, checkExemption}. `initial` is for tests and the print view of saved data. */
export function useCommercial(jobId, initial = null) {
  const [data, setData] = useState(initial)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)
  useEffect(() => {
    if (initial || !jobId) return undefined
    let live = true
    call(`/api/jobs/${jobId}/commercial`).then((d) => { if (live) { setData(d); setError('') } }).catch((e) => { if (live) setError(e.message) })
    return () => { live = false }
  }, [jobId, initial])
  const checkExemption = useCallback(() => {
    setChecking(true)
    setError('')
    call(`/api/jobs/${jobId}/commercial/exemption`, { method: 'POST' })
      .then((exemption) => setData((d) => ({ ...d, exemption }))).catch((e) => setError(e.message)).finally(() => setChecking(false))
  }, [jobId])
  return { data, error, checking, checkExemption }
}
