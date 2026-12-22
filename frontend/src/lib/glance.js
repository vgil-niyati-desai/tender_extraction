// Short "label · value" lines for the qualification thresholds and the needs-attention list (Overview "Bid at a
// glance" and the Bid decision summary). Display text from display.json wins; otherwise a deterministic short form
// built from the row's numeric rule. Never a year list or the full requirement: that stays on the eligibility row.
import { deadlineState, keyThresholds } from './bid.js'
import { pqText, shortRule } from './display.js'
import { asObject, fmtNum, isEmpty, lakhCrore, str } from './format.js'

const PCT_OF = { percent_of_contract_value: 'of contract value', percent_of_estimate: 'of estimate', percent_of_estimated_cost: 'of estimated cost' }

/** Deterministic short value for a row's numeric rule, a little richer than shortRule (percent-of, average, ₹0). */
export function ruleShort(rule) {
  const r = asObject(rule)
  const metric = str(r.metric).toLowerCase()
  const unit = str(r.unit)
  const n = !isEmpty(r.min_value) ? r.min_value : null
  if (n !== null && PCT_OF[unit]) return `≥ ${fmtNum(n)}% ${PCT_OF[unit]}`
  if (n !== null && Number(n) === 0 && /^inr|^rs$|₹/i.test(unit) && /net_?worth|profit/.test(metric)) return 'Positive'
  // "one of" alternatives: a rupee amount (with its % of estimate when printed)
  const alt = Array.isArray(r.alternatives) ? r.alternatives.find((a) => !isEmpty(asObject(a).value_abs)) : null
  if (alt) {
    const amount = lakhCrore(alt.value_abs) || `₹${fmtNum(alt.value_abs)}`
    return `≥ ${amount}${!isEmpty(alt.pct_of_estimate) ? ` (${fmtNum(alt.pct_of_estimate)}% of estimate)` : ''}`
  }
  let s = shortRule(r)
  if (!s) return ''
  s = s.replace(/^([≥≤]\s*1)\s+(project|year|person|order|work)s\b/, '$1 $2')
  if (/^average/.test(metric) && /₹/.test(s)) s += ' average'
  return s
}

/** A compact threshold value from lib/bid.js (e.g. "5 years"), when it is short and is not a year list. */
function compactValue(v) {
  const t = str(v).trim()
  if (!t || t.length > 28 || !/\d/.test(t) || /^over\s/i.test(t) || /\d{4}\s*[-–]\s*\d{2}/.test(t)) return ''
  return t
}

/** Drop a trailing "(…)" from a row title when the value already carries the figure ("Mobile experience (2 Projects)"). */
const bareTitle = (t) => str(t).replace(/\s*\([^()]*\)\s*$/, '').trim() || str(t)

/**
 * Qualification thresholds as one short line each:
 * [{ id, kind, label, value, full, amended, unclear, repeatLabel }]
 *  - label: the kind ("Turnover"), or the row's headline when two rows share a kind and the value alone can't tell
 *    them apart;
 *  - value: display.json value_short → short rule → compact value → the row headline (never the long requirement);
 *  - full: the longer text for a tooltip (row title and the full threshold as amended);
 *  - repeatLabel: true when the label repeats the line above (the UI can leave it blank so the kind reads as a group).
 */
export function thresholdLines(view, display) {
  const rows = view?.eligibility?.rows || []
  const lines = keyThresholds(view).map((t, order) => {
    const row = rows.find((r) => r.id === t.id) || { id: t.id, title: t.title }
    const text = pqText(display, row)
    const llmShort = str(asObject(display?.pq?.[row.id ? String(row.id) : `#${row.index ?? ''}`]).value_short).trim()
    const headline = text.generated ? text.headline : str(row.title || t.title)
    const short = t.kind === 'jv' ? t.value : llmShort || ruleShort(row.ruleRaw) || compactValue(t.value)
    return { t, row, headline, short, order }
  })
  // within a kind, rows with a short value first (the figure leads, the wording-only rows follow)
  lines.sort((a, b) => a.t.rank - b.t.rank || Number(!a.short) - Number(!b.short) || a.order - b.order)
  const withShort = {}
  for (const l of lines) if (l.short) withShort[l.t.kind] = (withShort[l.t.kind] || 0) + 1
  let prevLabel = null
  return lines.map(({ t, row, headline, short }) => {
    // two rows of one kind that both carry a figure: name each by its headline so the figures can be told apart
    const label = short && withShort[t.kind] > 1 && t.kind !== 'jv' ? bareTitle(headline) : t.kindLabel
    const value = short || headline
    const full = [str(row.title || t.title), t.value && t.value !== value ? t.value : ''].filter(Boolean).join(': ')
    const repeatLabel = label === prevLabel
    prevLabel = label
    return { id: t.id, kind: t.kind, label, value, full, amended: t.amended, unclear: Boolean(t.unclear), repeatLabel }
  })
}

/** Needs-attention text, tightened for the glance list; falls back to the item's own text. */
export function attentionLine(item, view, now = new Date()) {
  const n = (s) => Number(str(s).match(/\d+/)?.[0] || 0)
  switch (item?.key) {
    case 'deadline': {
      const dl = deadlineState(view?.meta, now)
      if (!dl.known) return item.text
      if (dl.closed) return `Deadline passed · ${dl.value}`
      if (dl.days === 0) return `Deadline today · ${dl.value}`
      return `Deadline in ${dl.days} ${dl.days === 1 ? 'day' : 'days'} · ${dl.value}`
    }
    case 'opening': return 'Verify the bid opening date'
    case 'jv': return 'JV / consortium rule unclear'
    case 'amendments': { const c = n(item.text); return `${c} ${c === 1 ? 'change' : 'changes'} from amendments` }
    case 'unclear': { const c = n(item.text); return `${c} unclear ${c === 1 ? 'clause' : 'clauses'}` }
    case 'read': { const c = n(item.text); return `${c} ${c === 1 ? 'point' : 'points'} to read in the source` }
    default: return item?.text || ''
  }
}

/** snake_case enum values ("item_rate") read as words ("Item rate"); anything else unchanged. */
export function plainValue(v) {
  const t = str(v)
  return /^[a-z]+(?:_[a-z]+)+$/.test(t) ? t.charAt(0).toUpperCase() + t.slice(1).replace(/_/g, ' ') : t
}
