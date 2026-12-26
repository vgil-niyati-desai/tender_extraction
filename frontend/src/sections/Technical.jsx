import { Fragment, useEffect, useMemo, useState } from 'react'
import { fmtNum, humanize, MODES, num, reasonLabel, str } from '../lib/format.js'
import { walk } from '../lib/tqTree.js'
import { parseRef } from '../lib/sources.js'
import { refCode } from '../lib/docs.js'
import { MARKS_NOT_FOUND, estimatedScore, groupName, marksNotFound, placePoints, referencedSection, sectionRefs } from '../lib/bid.js'
import { tqText } from '../lib/display.js'
import { useEvidence } from '../lib/evidence.js'
import { normaliseTechnical } from '../lib/techEvidence.js'
import { TechnicalCell, TechnicalDetail, TechnicalSummary } from './TechnicalEvidence.jsx'
import { ReadWarnings } from './EvidenceCheck.jsx'
import {
  AmendedChip, Card, Chip, Disclosure, Empty, Icon, Lead, Quote, SourceChips, useAnalysis, Value,
} from '../components/ui.jsx'

const squash = (t) => str(t).replace(/\s+/g, ' ').trim()
const bare = (t) => squash(t).toLowerCase().replace(/[^a-z0-9]+/g, '')
const escRe = (t) => t.replace(/[.*+?^$()|[\]{}\\]/g, '\\$&')

/** First sentence of a clause ("Rs. 5", "No. 3", "7.5 Cr" don't end one). */
function firstSentence(t) {
  const re = /[.;]\s+(?=[A-Z([]|[a-z]\))/g
  let m
  while ((m = re.exec(t))) {
    const before = t.slice(0, m.index)
    if (/(?:\b(?:rs|no|nos|viz|i\.e|e\.g|etc|sl|approx|min|max|yrs?)|\d)$/i.test(before) || before.length < 24) continue
    return t.slice(0, m.index + (t[m.index] === '.' ? 1 : 0))
  }
  return t
}

/**
 * The one muted line under a collapsed row: the LLM value line when there is one, else the first sentence of the
 * description with what the row already says taken out (the title, "N Marks", the slab list that opens on expand,
 * and the "as per Section x" phrase the Read-the-requirement link covers). Empty when nothing is left.
 */
/** The marks column already shows "15": drop a trailing " – 15 marks" from the headline and a bare "15 marks" line. */
const MARKS_ONLY = /^\s*(?:max(?:imum)?\s*)?[\d.]+\s*marks?\s*$/i
export function stripMarks(headline) {
  return String(headline || '').replace(/\s*[–—-]\s*(?:max(?:imum)?\s*)?[\d.]+\s*marks?\s*$/i, '').trim() || String(headline || '')
}

function previewLine(node, text, hasReadLink) {
  if (text.valueShort && !MARKS_ONLY.test(text.valueShort)) return text.valueShort
  if (text.valueShort && text.summary) return ''
  let rest = squash(node.detail?.description)
  if (!rest) return ''
  for (const t of [text.headline, node.title, node.fullTitle].map(squash).filter(Boolean)) {
    // only strip a title used as a heading ("Team Leader: 5 Marks", "Turnover. Slabs: …"), not one that runs on
    const re = new RegExp(`^${escRe(t)}\\s*[.:\\-–]\\s*`, 'i')
    if (re.test(rest)) { rest = rest.replace(re, ''); break }
  }
  rest = rest.replace(/^\(?\d+(?:\.\d+)?\s*marks?\)?\s*[.:,;]?\s*/i, '')
  if (node.detail?.slabs?.length) rest = rest.replace(/\s*\bslabs?\s*:.*$/i, '')
  if (hasReadLink) rest = rest.replace(/[[(][^[\]()]*\bas per section\b[^\])]*[\])]\.?/i, '')
  rest = rest.trim()
  let first = firstSentence(rest)
  // a first sentence that only restates the title ("The Bidder's experience of X."): the next one says more
  const h = bare(text.headline)
  const restates = (t) => bare(t).includes(h) || h.includes(bare(t))
  if (restates(first) && rest.length > first.length + 12) first = firstSentence(rest.slice(first.length).trim())
  rest = first
  if (bare(rest).length < 4 || h.includes(bare(rest))) return ''
  return rest
}

function pointsLabel(n) {
  return `${n} ${n === 1 ? 'point' : 'points'} to check`
}

/** Small calm marker for a row that has points to check. */
export function PointsMarker({ n, onClick }) {
  if (!n) return null
  const body = <><span className="pt-dot" aria-hidden="true" />{pointsLabel(n)}</>
  return onClick
    ? <button type="button" className="pt-marker is-button" onClick={(e) => { e.stopPropagation(); onClick() }}>{body}</button>
    : <span className="pt-marker">{body}</span>
}

/** Unclear / conflicting clauses and items to read on the source page, as placed by placePoints. */
export function PointsList({ points, label = 'Points to check' }) {
  const { view } = useAnalysis()
  if (!points?.length) return null
  const items = view?.review?.items || []
  return (
    <div className="pt-block">
      {label && <span className="pt-label">{label} ({points.length})</span>}
      <ul className="pt-list">
        {points.map((p) => {
          if (p.kind === 'unclear') {
            const refs = parseRef(p.page, view?.docs?.defaultFile).map((r) => ({ ...r, quote: p.quote }))
            return (
              <li key={p.key} className="pt-item">
                <div className="pt-head">
                  <span className="pt-kind">{p.origin === 'validation' ? 'Found when cross-checking' : 'Unclear or conflicting clause'}</span>
                  <SourceChips refs={refs} />
                </div>
                <p className="pt-text">{p.text}</p>
                {p.quote && <Quote text={p.quote} />}
              </li>
            )
          }
          const values = Object.entries(items.find((it) => it.key === p.key)?.values || {})
          const reasons = (p.reasons || []).map(reasonLabel)
          return (
            <li key={p.key} className="pt-item">
              <div className="pt-head">
                <span className="pt-kind">Read on the source page</span>
                <SourceChips refs={p.refs} />
              </div>
              <p className="pt-text">
                {reasons.length ? `${reasons.join('. ')}.` : 'Check this against the printed page before relying on it.'}
              </p>
              {values.length > 0 && (
                <dl className="pt-values">
                  {values.map(([who, v]) => <div key={who}><dt>{humanize(who)}</dt><dd>{str(v)}</dd></div>)}
                </dl>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function SlabTable({ slabs }) {
  const withRange = slabs.some((s) => slabRange(s))
  return (
    <table className="tq-slabs">
      <thead>
        <tr><th>Slab</th>{withRange && <th>Range</th>}<th className="r">Marks</th></tr>
      </thead>
      <tbody>
        {slabs.map((s, i) => (
          <tr key={i}>
            <td>{s.label || '—'}</td>
            {withRange && <td className="num">{slabRange(s) || '—'}</td>}
            <td className="r num strong">{fmtNum(s.marks)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** "as per Section 2.3": a link that opens the referenced section's page (else the row's own source page). */
function readTarget(view, node) {
  const section = referencedSection(node.detail?.description)
  const ref = section ? sectionRefs(view, section)[0] || node.detail?.refs?.[0] : null
  return ref ? { section, ref } : null
}

function ReadRequirement({ node }) {
  const { view, openSource } = useAnalysis()
  const target = readTarget(view, node)
  if (!target) return null
  const { section, ref } = target
  return (
    <button type="button" className="tq-readlink" title={`Open Section ${section} in the source`}
      onClick={(e) => { e.stopPropagation(); openSource(ref) }}>
      <Icon name="file" size={13} />
      <span>Read the requirement</span>
      <span className="tq-readlink-where">Section {section} · {refCode(ref, view?.docs)}</span>
    </button>
  )
}

function slabRange(s) {
  const lo = num(s.min)
  const hi = num(s.max)
  if (lo === null && hi === null) return ''
  if (lo !== null && hi !== null) return `${fmtNum(lo)} – ${fmtNum(hi)}`
  return lo !== null ? `≥ ${fmtNum(lo)}` : `≤ ${fmtNum(hi)}`
}

function SelfScoreInput({ node }) {
  const { desk, deskActions } = useAnalysis()
  const saved = node.id ? desk?.scores?.[node.id] : null
  const [val, setVal] = useState(saved?.marks !== undefined && saved?.marks !== null ? String(saved.marks) : '')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    setVal(saved?.marks !== undefined && saved?.marks !== null ? String(saved.marks) : '')
    setErr('')
  }, [saved?.marks, node.id])

  if (!deskActions || !node.id || node.qualitative || node.children.length > 0) return null
  const max = node.effective > 0 ? node.effective : null

  const commit = async (raw) => {
    const trimmed = String(raw).trim()
    const currentSaved = saved?.marks !== undefined && saved?.marks !== null ? String(saved.marks) : ''
    if (trimmed === currentSaved) return
    if (trimmed === '') {
      setSaving(true)
      setErr('')
      try { await deskActions.updateScore(node.id, null, '') } catch (e) { setErr(e.message) } finally { setSaving(false) }
      return
    }
    const parsed = Number(trimmed)
    if (!Number.isFinite(parsed) || parsed < 0 || (max !== null && parsed > max)) {
      setErr(max !== null ? `0–${fmtNum(max)}` : '≥ 0')
      return
    }
    setSaving(true)
    setErr('')
    try { await deskActions.updateScore(node.id, parsed, saved?.note || '') } catch (e) { setErr(e.message) } finally { setSaving(false) }
  }

  return (
    <div className="score-cell" onClick={(e) => e.stopPropagation()}>
      <div className="score-input-wrap">
        <input
          type="number"
          step="0.5"
          min="0"
          max={max ?? undefined}
          className="score-input"
          aria-label={`Self-score for ${node.title}`}
          placeholder="—"
          value={val}
          disabled={saving}
          onChange={(e) => { setVal(e.target.value); if (err) setErr('') }}
          onBlur={() => commit(val)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.currentTarget.blur() } }}
        />
        {max !== null && <span className="score-max num">/ {fmtNum(max)}</span>}
      </div>
      {err && <span className="score-err">{err}</span>}
    </div>
  )
}

function LeafDetail({ node, points, text }) {
  const d = node.detail
  const { desk, deskActions, printAll } = useAnalysis()
  const saved = node.id ? desk?.scores?.[node.id] : null
  const [note, setNote] = useState(saved?.note || '')
  const [saving, setSaving] = useState(false)
  useEffect(() => { setNote(saved?.note || '') }, [saved?.note, node.id])

  if (!d) return null
  const modeInfo = d.mode ? MODES[d.mode] : null
  const canNote = !printAll && deskActions && node.id && !node.qualitative && !node.children.length

  const saveNote = async () => {
    if (!deskActions || !node.id || saved?.marks === undefined || saved?.marks === null) return
    setSaving(true)
    try { await deskActions.updateScore(node.id, saved.marks, note.trim()) } finally { setSaving(false) }
  }

  return (
    <div className="tq-detail">
      <div className="tq-detail-main">
        {text?.summary && <p className="tq-summary-line">{text.summary}</p>}
        {d.description && (
          <div>
            <span className="tq-label">{node.children.length > 0 ? 'How it is scored' : 'What the tender asks'}</span>
            <p className="tq-prose">{d.description}</p>
          </div>
        )}
        {!node.children.length && d.perUnit && <PerUnit p={d.perUnit} />}
        {d.slabs.length > 0 && (
          <div>
            <span className="tq-label">Scoring slabs</span>
            <SlabTable slabs={d.slabs} />
          </div>
        )}
        {d.amendmentText && d.amendmentText !== d.description && (
          <div><span className="tq-label">Amendment wording</span><p className="tq-prose">{d.amendmentText}</p></div>
        )}
        {d.requirementBefore && (
          <div className="tq-before">
            <span className="tq-label">Original wording, before the amendment</span>
            <p className="tq-prose">{d.requirementBefore}</p>
          </div>
        )}
        {node.children.length > 0 && d.perUnit && <PerUnit p={d.perUnit} />}
        <PointsList points={points} />
        {d.extra.length > 0 && (
          <dl className="kv-inline">{d.extra.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        )}
        {d.clauseText && (
          <Disclosure summary="Full clause text from the tender">
            <pre className="clause">{d.clauseText}</pre>
          </Disclosure>
        )}
      </div>

      <div className="tq-detail-side">
        {modeInfo && (
          <div><span className="tq-label">Assessed by</span><p title={modeInfo.title}>{modeInfo.title}</p></div>
        )}
        <div>
          <span className="tq-label">Evidence to submit</span>
          <p>{d.evidence || '—'}</p>
        </div>
        <div>
          <span className="tq-label">Source in tender</span>
          <div className="tq-src">
            <SourceChips refs={d.refs} />
            <Quote text={d.quote} />
          </div>
        </div>
        {canNote && (
          <div className="tq-note" onClick={(e) => e.stopPropagation()}>
            <label className="tq-label" htmlFor={`note-${node.id}`}>Note on our self-score</label>
            <div className="tq-note-row">
              <input
                id={`note-${node.id}`}
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={saved ? 'Why we expect these marks' : 'Enter a score first'}
                disabled={!saved || saving}
              />
              <button
                type="button"
                className="btn small"
                disabled={!saved || saving || note.trim() === (saved?.note || '').trim()}
                onClick={saveNote}
              >
                Save note
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

function PerUnit({ p }) {
  return (
    <p className="tq-perunit">
      {fmtNum(p.marks)} marks per {p.unit || 'unit'}
      {p.cap !== null && `, capped at ${fmtNum(p.cap)} marks`}
    </p>
  )
}

function NodeRows({ node, depth, open, toggle, focus, showSelf, byRow, te }) {
  const { desk, display, view } = useAnalysis()
  const points = node.id ? byRow[node.id] : null
  const isOpen = open.has(node.key)
  const d = node.detail
  const hasKids = node.children.length > 0
  const hasDetail = Boolean(d) && (!hasKids || Boolean(node.row))
  const expandable = hasKids || hasDetail
  const text = tqText(display, node)
  const hasReadLink = !hasKids && Boolean(d) && Boolean(readTarget(view, node))
  const preview = !hasKids && d && !isOpen ? previewLine(node, text, hasReadLink) : ''

  let groupSelf = null
  if (hasKids && desk?.scores) {
    let sum = 0
    let any = false
    walk(node.children, (c) => {
      if (!c.children.length && c.id && desk.scores[c.id] && num(desk.scores[c.id].marks) !== null) {
        sum += num(desk.scores[c.id].marks)
        any = true
      }
    })
    if (any) groupSelf = Math.round(sum * 100) / 100
  }
  const showSuggested = Boolean(te?.data?.result)
  const cols = 4 + (showSelf ? 1 : 0) + (showSuggested ? 1 : 0)

  return (
    <Fragment>
      <tr
        id={node.id ? `item-${node.id}` : undefined}
        data-item={node.id && node.row ? `tq:${node.id}` : undefined}
        className={`tq-row depth-${Math.min(depth, 3)} ${hasKids ? 'is-group' : ''} ${isOpen ? 'open' : ''} ${expandable ? 'is-expandable' : ''} ${focus && node.id === focus ? 'focused' : ''}`}
        onClick={() => expandable && toggle(node.key)}
      >
        <td className="tq-code" title={node.serial || undefined} style={{ paddingLeft: `${16 + depth * 16}px` }}>{node.serial || '—'}</td>
        <td className="tq-main" style={{ paddingLeft: `${16 + depth * 10}px` }}>
          <div className="tq-title">
            <span title={!hasKids && text.generated && text.headline !== node.title ? node.title : undefined}>
              {hasKids ? groupName(node) : stripMarks(text.headline)}
            </span>
            {d?.subject && <AmendedChip subject={d.subject} by={d.amendedBy} />}
            {!d?.subject && node.qualitative && <Chip tone="muted">Unscored</Chip>}
          </div>
          {preview && <p className="tq-desc" title={squash(d.description)}>{preview}</p>}
          {hasReadLink && <ReadRequirement node={node} />}
          {hasKids && <p className="tq-meta">{node.children.length} sub-criteria</p>}
          {!isOpen && points?.length > 0 && <p className="tq-points"><PointsMarker n={points.length} /></p>}
        </td>
        <td className="tq-marks num">{node.qualitative ? '—' : fmtNum(node.effective)}</td>
        {showSuggested && <td className="tq-suggested num"><TechnicalCell te={te} node={node} /></td>}
        {showSelf && (
          <td className="tq-self num">
            {hasKids
              ? (groupSelf !== null ? <span className="strong">{fmtNum(groupSelf)}</span> : <span className="muted">—</span>)
              : <SelfScoreInput node={node} />}
          </td>
        )}
        <td className="tq-chev">{expandable && <Icon name="chevron" size={16} className="rot" />}</td>
      </tr>
      {isOpen && hasDetail && (
        <tr className="tq-detail-row">
          <td colSpan={cols}>
            {showSuggested && !hasKids && <div className="te-detail-wrap"><TechnicalDetail te={te} node={node} /></div>}
            <LeafDetail node={node} points={points} text={text} />
          </td>
        </tr>
      )}
      {isOpen && node.children.map((c) => (
        <NodeRows key={c.key} node={c} depth={depth + 1} open={open} toggle={toggle} focus={focus} showSelf={showSelf} byRow={byRow} te={te} />
      ))}
    </Fragment>
  )
}

/** Marks still open: the scoreable items VGIL has not given a self-score yet. */
function openMarks(tree, desk) {
  let sum = 0
  walk(tree, (n) => {
    if (n.children.length || !n.id || n.qualitative) return
    const m = desk?.scores?.[n.id]?.marks
    if (m === undefined || m === null || num(m) === null) sum += n.effective || 0
  })
  return Math.round(sum * 100) / 100
}

const VERDICT_TONE = { qualifies: 'ok', on_track: 'ok', short_so_far: 'warn', below: 'bad' }

/** "Estimated technical score: X / 100 vs minimum 60", with a labelled meter and a plain verdict. */
function ScoreEstimate({ tree }) {
  const { view, desk, deskActions, printAll } = useAnalysis()
  const est = estimatedScore(view, desk)
  const canEnter = Boolean(deskActions) && !printAll
  const max = est.max ?? null
  const min = est.min
  const scored = est.scored > 0
  const open = openMarks(tree, desk)
  const tone = VERDICT_TONE[est.verdict] || null
  const gap = min !== null ? Math.round((min - est.score) * 100) / 100 : null
  const left = `${est.unscored} of ${est.items} ${est.items === 1 ? 'item' : 'items'} not scored yet`

  let head = ''
  let line
  if (!scored && !canEnter) line = 'VGIL has not entered self-scores yet.'
  else if (!scored) line = `Enter VGIL's expected marks in the "Our score" column below. The estimate adds them up${min !== null ? ` against the minimum of ${fmtNum(min)}` : ''}.`
  else if (min === null) line = `The tender states no minimum technical score. ${est.unscored ? left : `All ${est.items} items scored`}.`
  else if (est.verdict === 'qualifies') { head = 'Qualifies'; line = `${fmtNum(-gap)} above the minimum of ${fmtNum(min)}. All ${est.items} items scored.` }
  else if (est.verdict === 'on_track') { head = 'On track'; line = `Already at the minimum of ${fmtNum(min)}. ${left}.` }
  else if (est.verdict === 'short_so_far') {
    head = `Short by ${fmtNum(gap)} so far`
    line = `${left}${open ? `, worth up to ${fmtNum(open)} marks${open < gap ? `: not enough to reach ${fmtNum(min)}` : ''}` : ''}.`
  } else { head = `Short by ${fmtNum(gap)}`; line = `All ${est.items} items scored. The tender's minimum is ${fmtNum(min)}.` }

  const scale = max || Math.max(min || 0, est.score) || 1
  const pct = (x) => `${Math.min(100, Math.max(0, (x / scale) * 100))}%`

  return (
    <div className={`tq-est ${tone ? `tone-${tone}` : ''}`}>
      <span className="tq-est-label">Estimated technical score</span>
      <div className="tq-est-figure">
        <span className="tq-est-score num">{scored ? fmtNum(est.score) : '—'}</span>
        {max !== null && <span className="tq-est-max num">/ {fmtNum(max)}</span>}
        {min !== null && <span className="tq-est-min">vs minimum {fmtNum(min)}</span>}
        {head && <span className={`tq-est-verdict tone-${tone}`}>{head}</span>}
      </div>
      <div className="tq-meter" role="meter" aria-label="Estimated technical score" aria-valuemin={0}
        aria-valuemax={scale} aria-valuenow={est.score}>
        <div className="tq-meter-track">
          {scored && <span className="tq-meter-fill" style={{ width: pct(est.score) }} />}
          {min !== null && <span className="tq-meter-min" style={{ left: pct(min) }} />}
        </div>
        {min !== null && (
          <span className="tq-meter-min-label" style={{ left: pct(min) }}>Minimum {fmtNum(min)}</span>
        )}
      </div>
      <p className="tq-est-line">{line}</p>
    </div>
  )
}

export default function Technical() {
  const { view, deskActions, focus, printAll, desk, jobId } = useAnalysis()
  const { tree, totals, personnel, rows, categoryMinimums, qualitative } = view.technical
  const te = useEvidence(jobId, { enabled: !printAll && Boolean(jobId) && Boolean(rows), path: 'technical-evidence', normalise: normaliseTechnical })
  const showSuggested = Boolean(te.data?.result)
  const method = view.method
  const showSelf = Boolean(deskActions) && !printAll
  const allKeys = useMemo(() => { const k = []; walk(tree, (n) => k.push(n.key)); return k }, [tree])
  const [open, setOpen] = useState(() => new Set(tree.filter((n) => n.children.length).map((n) => n.key)))

  useEffect(() => {
    if (!focus) return
    const keys = []
    walk(tree, (n) => { if (n.rowIds.includes(focus)) keys.push(n.key) })
    setOpen((s) => new Set([...s, ...keys]))
    const t = window.setTimeout(() => document.getElementById(focus === 'total' ? 'tq-total' : `item-${focus}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 60)
    return () => window.clearTimeout(t)
  }, [focus, tree])

  const shown = printAll ? new Set(allKeys) : open
  const toggle = (k) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n })
  const tw = num(method.technical_weight)
  const cw = num(method.commercial_weight)
  const weights = tw !== null && cw !== null
  const minTech = num(method.min_technical_score)
  const est = estimatedScore(view, desk)
  const byRow = useMemo(() => placePoints(view).byRow, [view])
  const groupOf = useMemo(() => {
    const m = {}
    walk(tree, (n, depth, parent) => { if (parent && parent.children.length) m[n.key] = groupName(parent) })
    return m
  }, [tree])
  const total = totals.stated ?? totals.computed
  const methodText = [method.type, weights ? `technical ${Math.round(tw * 100)}% : financial ${Math.round(cw * 100)}%` : ''].filter(Boolean).join(' · ')

  const lead = rows
    ? `The tender gives ${fmtNum(total)} technical marks across ${totals.criteria} ${totals.criteria === 1 ? 'criterion' : 'criteria'}`
      + (minTech !== null ? `, and a bidder needs at least ${fmtNum(minTech)} to qualify` : '')
      + (weights ? `. The technical score counts for ${Math.round(tw * 100)}% of the final score` : '')
      + '. VGIL can optionally enter its own expected marks against each item.'
    : marksNotFound(view) ? MARKS_NOT_FOUND : 'This tender has no technical marks table.'

  const addUp = []
  if (totals.totalMismatch) addUp.push(`The criteria add up to ${fmtNum(totals.computed)}, while the tender states ${fmtNum(totals.stated)}.`)
  if (totals.mismatches.length) addUp.push(`Sub-criteria marks differ from the stated criterion marks for ${totals.mismatches.map((m) => `${m.serial} (${fmtNum(m.childSum)} of ${fmtNum(m.stated)})`).join(', ')}.`)

  return (
    <div className="section">
      <Lead>{lead}</Lead>
      {!printAll && <ReadWarnings warnings={te.data?.extractionWarnings} />}

      {!rows ? (
        <Empty>{marksNotFound(view)
          ? `Technical marks count in this tender${method.type ? ` (${method.type})` : ''}, but no row of the marks table could be read.`
          : `No technical scoring in this tender${method.type ? ` (${method.type})` : ''}. Bids are evaluated on eligibility and price.`}</Empty>
      ) : (
        <>
          <section className="card tq-summary" id="tq-total">
            <ScoreEstimate tree={tree} />
            <dl className="tq-facts">
              <div>
                <dt>Total marks</dt>
                <dd className="num">{fmtNum(total)}</dd>
              </div>
              <div>
                <dt>Minimum to qualify</dt>
                <dd className="num">{minTech !== null ? fmtNum(minTech) : 'Not stated'}</dd>
              </div>
              {methodText && (
                <div>
                  <dt>Method</dt>
                  <dd className="tq-fact-text">{methodText}</dd>
                </div>
              )}
            </dl>
            {addUp.length > 0 && <p className="tq-quiet">{addUp.join(' ')}</p>}
          </section>

          {!printAll && te.data && <TechnicalSummary te={te} />}

          <div className="tq-tools">
            <span className="tq-meta">{totals.leaves} scored items. Open a row for the evidence to submit, source pages and the full clause.</span>
            <span className="spacer" />
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set(allKeys))}>Expand all</button>
            <button type="button" className="btn small ghost" onClick={() => setOpen(new Set())}>Collapse all</button>
          </div>

          <div className="table-wrap">
            <table className="tq-table">
              <colgroup>
                <col className="tq-col-code" />
                <col />
                <col className="tq-col-marks" />
                {showSuggested && <col className="tq-col-suggested" />}
                {showSelf && <col className="tq-col-self" />}
                <col className="tq-col-chev" />
              </colgroup>
              <thead>
                <tr>
                  <th>Code</th>
                  <th>Criterion</th>
                  <th className="r">Marks</th>
                  {showSuggested && <th className="r" title="Suggested from company documents: proven marks, then possible ones">Suggested</th>}
                  {showSelf && <th className="r">Our score</th>}
                  <th aria-label="Expand" />
                </tr>
              </thead>
              <tbody>
                {tree.map((n) => (
                  <NodeRows key={n.key} node={n} depth={0} open={shown} toggle={toggle} focus={focus} showSelf={showSelf} byRow={byRow} te={te} />
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td />
                  <td className="tq-title">Total</td>
                  <td className="tq-marks num">{fmtNum(totals.computed)}</td>
                  {showSuggested && (
                    <td className="tq-suggested num">
                      {te.data.result.marksReliable
                        ? <span className="te-cell"><strong>{fmtNum(te.data.result.totals.proven ?? 0)}</strong>
                            {(te.data.result.totals.possible || 0) > 0 && <span className="te-cell-more">+{fmtNum(te.data.result.totals.possible)} possible</span>}</span>
                        : <span className="muted">—</span>}
                    </td>
                  )}
                  {showSelf && (
                    <td className="tq-self num">
                      {est.scored > 0
                        ? <strong className={est.verdict === 'below' || est.verdict === 'short_so_far' ? 'tone-text-bad' : ''}>{fmtNum(est.score)}</strong>
                        : <span className="muted">—</span>}
                    </td>
                  )}
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
        </>
      )}

      {(personnel.roles.length > 0 || personnel.unmatched.length > 0) && (
        <Card title="Key personnel" count={personnel.roles.length || personnel.unmatched.length} sub="Roles the tender asks for and the marks for their CVs">
          {personnel.roles.length > 0 && (
            <div className="table-wrap">
              <table className="grid tq-people">
                <colgroup>
                  <col className="tq-pcol-role" />
                  <col />
                  <col className="tq-pcol-cv" />
                  <col className="tq-pcol-marks" />
                </colgroup>
                <thead>
                  <tr><th>Role</th><th>Qualification &amp; experience</th><th>CV scoring</th><th className="r">Marks</th></tr>
                </thead>
                <tbody>
                  {personnel.roles.map((p) => (
                    <tr key={p.key}>
                      <td>
                        <div className="tq-title">{p.serial && <span className="tq-code tq-code-inline">{p.serial}</span>}{p.role}</div>
                        {(groupOf[p.key] || p.group) && <div className="tq-meta">{groupOf[p.key] || p.group}</div>}
                      </td>
                      <td>
                        {p.required.length > 0 ? p.required.map((q, i) => (
                          <div key={i} className="tq-req">
                            {[q.count ? `${q.count} ×` : '', q.qualification, q.experience_years ? `${q.experience_years}+ yrs` : '', q.max_age ? `max age ${q.max_age}` : ''].filter(Boolean).join(' · ') || '—'}
                          </div>
                        )) : '—'}
                      </td>
                      <td className="tq-cv">
                        <div>{p.description || '—'}</div>
                        {p.slabs.length > 0 && (
                          <div className="tq-meta">{p.slabs.map((s) => `${s.label}: ${fmtNum(s.marks)}`).join(' · ')}</div>
                        )}
                        {p.evidence && <div className="tq-meta">CV / proof: {p.evidence}</div>}
                      </td>
                      <td className="r tq-marks num">{fmtNum(p.marks)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {personnel.unmatched.length > 0 && (
            <>
              <h4 className="sub-head">Other personnel named in eligibility or conditions</h4>
              <div className="table-wrap">
                <table className="grid">
                  <thead><tr><th>Role</th><th>Count</th><th>Qualification</th><th>Experience</th><th>Max age</th></tr></thead>
                  <tbody>
                    {personnel.unmatched.map((q, i) => (
                      <tr key={i}>
                        <td><strong>{q.role || '—'}</strong></td>
                        <td className="num">{q.count ?? '—'}</td>
                        <td>{q.qualification || '—'}</td>
                        <td className="num">{q.experience_years ? `${q.experience_years} years` : '—'}</td>
                        <td className="num">{q.max_age ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </Card>
      )}

      {categoryMinimums.length > 0 && <Card title="Minimum marks per category"><Value v={categoryMinimums} /></Card>}
      {qualitative.length > 0 && <Card title="Qualitative (unscored) criteria"><Value v={qualitative} /></Card>}
    </div>
  )
}
