// Technical evaluation as a tree: criterion -> sub-criteria -> (slabs on each leaf), with marks rolled up.
//
// The rubric has no parent pointer. The hierarchy is read from each row's serial (sub_no, else rfp_sl_no), the same
// way the pipeline groups rows (normalise._collapse_groups / validate sub_no): "3(a)" and "3.1" are under "3",
// "III.1.a" under "III.1" under "III", "B1" under "B". Rows that share one serial are parts of one criterion.
// An is_group row is a header whose own marks are carried by its sub-rows (group_max). Nothing is dropped: every
// row ends up in exactly one node.
import { asArray, fmtNum, num, str } from './format.js'

const NOISE = /^(sl|no|s|sr|clause|para|item|criteria|criterion|section)$/i

export function segments(serial) {
  const tokens = str(serial).match(/[A-Za-z]+|\d+/g) || []
  while (tokens.length > 1 && NOISE.test(tokens[0])) tokens.shift()
  return tokens
}

function rowMarks(row) {
  if (row.is_group) return num(row.group_max)
  return num(row.max_marks)
}

const SPLIT = /\s+[-–—:]\s+|:\s+/

/** Common leading phrase of titles ("Team CVs/Credential - Team Leader", "... - Data Analyst" -> "Team CVs/Credential"). */
export function commonPrefix(titles) {
  const parts = titles.map((t) => str(t).split(SPLIT).map((x) => x.trim()))
  if (parts.length < 2 || parts.some((p) => p.length < 2)) return ''
  const first = parts[0][0]
  return parts.every((p) => p[0].toLowerCase() === first.toLowerCase()) ? first : ''
}

function stripPrefix(title, prefix) {
  const t = str(title)
  if (!prefix) return t
  const rest = t.slice(prefix.length).replace(/^\s*[-–—:]\s*/, '')
  return rest && t.toLowerCase().startsWith(prefix.toLowerCase()) ? rest : t
}

function leaf(entry, prefix = '') {
  const { row, index } = entry
  const stated = rowMarks(row)
  const qualitative = Boolean(row.qualitative)
  return {
    kind: 'leaf', key: `row:${row.id ?? index}`, id: row.id ?? `row ${index + 1}`, index, row,
    serial: str(row.sub_no || row.rfp_sl_no), title: stripPrefix(row.title, prefix) || str(row.id),
    fullTitle: str(row.title), stated, childSum: null, effective: qualitative ? 0 : (stated ?? 0), qualitative,
    mismatch: null, pipelineWarning: str(row.group_mismatch), children: [], rowIds: [row.id ?? `row ${index + 1}`],
  }
}

export function buildTree(rows) {
  const root = { children: new Map(), rows: [], order: -1 }
  asArray(rows).forEach((row, index) => {
    if (!row || typeof row !== 'object') return
    let path = segments(row.sub_no || row.rfp_sl_no)
    if (!path.length) path = [`#${row.id ?? index}`]
    let node = root
    for (const seg of path) {
      if (!node.children.has(seg)) node.children.set(seg, { seg, children: new Map(), rows: [], order: index })
      node = node.children.get(seg)
    }
    node.rows.push({ row, index })
  })

  function convert(trie, path) {
    const kids = [...trie.children.values()].sort((a, b) => a.order - b.order)
      .map((k) => convert(k, [...path, k.seg])).filter(Boolean)
    const rowsHere = trie.rows
    const header = rowsHere.find((e) => e.row.is_group) || (rowsHere.length === 1 && kids.length ? rowsHere[0] : null)
    const parts = rowsHere.filter((e) => e !== header)
    if (!header && parts.length === 1 && !kids.length) return leaf(parts[0])
    const prefix = header ? '' : commonPrefix([...parts.map((e) => e.row.title), ...kids.map((k) => k.fullTitle)])
    const children = [...parts.map((e) => leaf(e, prefix || commonPrefix([header?.row.title, e.row.title].filter(Boolean)))),
      ...kids].sort((a, b) => a.index - b.index)
    if (prefix) for (const c of children) c.title = stripPrefix(c.fullTitle, prefix) || c.title
    // parts the tender prints under one serial ("C" six times) are numbered here (C1, C2 …) so they can be told apart
    const sameSerial = children.filter((c) => c.kind === 'leaf' && segments(c.serial).join('.') === path.join('.'))
    if (sameSerial.length > 1) {
      sameSerial.forEach((c, i) => {
        c.printedSerial = c.serial
        c.serial = /\d$/.test(c.serial) ? `${c.serial}.${i + 1}` : `${c.serial}${i + 1}`
        c.serialNumberedHere = true
      })
    }
    if (!children.length && !header) return null
    if (!header && children.length === 1) return children[0]
    if (header && !children.length) return leaf(header)
    const childSum = children.reduce((s, c) => s + (c.effective || 0), 0)
    let stated = header ? rowMarks(header.row) : null
    if (stated === 0 && !header?.row.is_group) stated = null
    const mismatch = stated !== null && Math.abs(childSum - stated) > 0.01 ? { childSum, stated } : null
    const serial = header ? str(header.row.rfp_sl_no || header.row.sub_no) : path.join('.')
    const index = header ? header.index : Math.min(...children.map((c) => c.index))
    const title = header ? str(header.row.title) : (prefix || `Criterion ${serial}`)
    return {
      kind: 'group', key: header ? `row:${header.row.id ?? header.index}` : `group:${path.join('.')}`,
      id: header ? (header.row.id ?? `row ${header.index + 1}`) : null, index, row: header ? header.row : null,
      serial, title, fullTitle: title, stated, childSum, effective: stated ?? childSum, qualitative: false, mismatch,
      pipelineWarning: header ? str(header.row.group_mismatch) : '', children,
      rowIds: [...(header ? [header.row.id ?? `row ${header.index + 1}`] : []), ...children.flatMap((c) => c.rowIds)],
    }
  }

  const top = [...root.children.values()].sort((a, b) => a.order - b.order)
    .map((k) => convert(k, [k.seg])).filter(Boolean)
  return top
}

export function walk(nodes, fn, depth = 0, parent = null) {
  for (const n of nodes) {
    fn(n, depth, parent)
    walk(n.children, fn, depth + 1, n)
  }
}

/** Totals and checks for the whole sheet. */
export function summarise(tree, statedTotal) {
  const computed = tree.reduce((s, n) => s + (n.effective || 0), 0)
  const stated = num(statedTotal)
  const mismatches = []
  walk(tree, (n) => {
    if (n.mismatch) mismatches.push({ key: n.key, id: n.id, serial: n.serial, title: n.title, ...n.mismatch })
  })
  let criteria = 0
  let leaves = 0
  walk(tree, (n, depth) => {
    if (depth === 0) criteria += 1
    if (!n.children.length) leaves += 1
  })
  let flatSum = 0
  walk(tree, (n) => { if (n.row && !n.row.is_group && !n.qualitative) flatSum += num(n.row.max_marks) || 0 })
  return {
    computed, stated, criteria, leaves, mismatches, flatSum,
    totalMismatch: stated !== null && Math.abs(computed - stated) > 0.01,
    label: stated !== null ? `${fmtNum(computed)} of ${fmtNum(stated)}` : fmtNum(computed),
  }
}
