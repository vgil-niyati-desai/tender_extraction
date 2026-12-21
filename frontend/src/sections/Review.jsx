import { humanize, reasonLabel, str } from '../lib/format.js'
import { parseRef } from '../lib/sources.js'
import { useEffect, useMemo, useState } from 'react'
import { placePoints } from '../lib/bid.js'
import { ambiguityLine } from '../lib/display.js'
import { walk } from '../lib/tqTree.js'
import { Card, Chip, Disclosure, Empty, Icon, Lead, SourceChips, useAnalysis, Value } from '../components/ui.jsx'

const SECTION_LABEL = {
  eligibility: 'Eligibility',
  technical: 'Technical',
  amendments: 'Amendments',
  tender_details: 'Dates & details',
  evaluation_method: 'Evaluation method',
}

const SECTION_NAME = { eligibility: 'Eligibility', technical: 'Technical', amendments: 'Amendments', conditions: 'Conditions' }

/** Where a point applies, from placePoints(): { key → { label, href } } for points placed on a row or an amendment. */
function usePlaces() {
  const { view, sectionHref } = useAnalysis()
  return useMemo(() => {
    const pts = placePoints(view)
    const pq = Object.fromEntries((view.eligibility?.rows || []).map((r) => [r.id, r]))
    const tq = {}
    if (view.technical?.tree) walk(view.technical.tree, (n) => { if (n.id) tq[n.id] = n })
    const subjects = Object.fromEntries((view.amendments?.subjects || []).map((x) => [x.id, x]))
    const out = {}
    for (const [rowId, list] of Object.entries(pts.byRow)) {
      const row = pq[rowId]
      const node = tq[rowId]
      const section = row ? (row.stage === 'bid' ? 'eligibility' : 'conditions') : 'technical'
      const name = row ? (row.title || rowId) : node ? `${node.serial ? `${node.serial} ` : ''}${node.title || rowId}` : rowId
      for (const p of list) out[p.key] = { label: name, area: SECTION_NAME[section], href: sectionHref(section, rowId) }
    }
    for (const [subjectId, list] of Object.entries(pts.bySubject)) {
      const subj = subjects[subjectId]
      for (const p of list) out[p.key] = { label: subj?.title || 'Amended clause', area: 'Amendments', href: sectionHref('amendments', subjectId) }
    }
    return out
  }, [view, sectionHref])
}

function PlaceLink({ place }) {
  if (!place) return null
  return (
    <a className="pt-place" href={place.href} onClick={(e) => e.stopPropagation()}>
      On: {place.label} <span className="pt-place-area">({place.area})</span>
    </a>
  )
}

function ItemRow({ it, place }) {
  const { printAll, sectionHref } = useAnalysis()
  const [open, setOpen] = useState(false)
  const shown = open || printAll
  const values = Object.entries(it.values)
  return (
    <li className={`check-row ${shown ? 'open' : ''}`}>
      <div className="check-main">
        <button type="button" className="check-head" aria-expanded={shown} onClick={() => setOpen(!open)}>
          <span className="check-title">{it.title || it.item}</span>
          <Icon name="chevron" size={16} className="check-chev" />
        </button>
        <div className="amb-meta">
          <span className="amb-kind">Read on the source page{place ? '' : ` · ${SECTION_LABEL[it.section] || humanize(it.section)}`}</span>
          {it.refs?.length > 0 ? <SourceChips refs={it.refs} max={2} /> : it.page ? <span className="muted num">{it.page}</span> : null}
          <PlaceLink place={place} />
        </div>
      </div>
      {shown && (
        <div className="check-body">
          <ul className="reasons">
            {it.reasons.map((r) => <li key={r}>{reasonLabel(r)}</li>)}
          </ul>
          {values.map(([who, v]) => (
            <div key={who} className="check-val"><span className="muted">{humanize(who)}:</span> {str(v)}</div>
          ))}
          {it.target && !place && <a className="btn small" href={sectionHref(it.target.section, it.target.focus)}>Open this item</a>}
        </div>
      )}
    </li>
  )
}

function AmbiguityItem({ a, index, baseFile, place }) {
  const { printAll, display } = useAnalysis()
  const [open, setOpen] = useState(false)
  const shown = open || printAll
  const issue = str(a.issue)
  let line = ambiguityLine(display, index, a) || 'Unclear clause'
  // No written one-liner: a long issue opens with its first sentence; the rest is on expand.
  if (line === issue && issue.length > 120) {
    const first = issue.match(/^(.{20,160}?[.?!])\s+(?=[A-Z'"‘“(])/)?.[1]
    if (first) line = first
  }
  // The full issue only needs its own paragraph when the one-liner is a rewrite of it.
  const showIssue = Boolean(issue) && line !== issue
  const expandable = showIssue || Boolean(a.quote)
  return (
    <li><div className="amb-head">
      <button type="button" className="amb-toggle" aria-expanded={shown} onClick={() => setOpen(!open)} disabled={!expandable}>
        <span className="amb-issue">{line}</span>
        {expandable && <Icon name="chevron" size={16} className={`check-chev ${shown ? 'is-open' : ''}`} />}
      </button>
      <div className="amb-meta">
        <span className="amb-kind">
          {a.origin === 'validation' ? 'Found by an automatic cross-check' : a.confirmed_by_validation ? 'Unclear clause, confirmed by a second check' : 'Possibly unclear or conflicting'}
        </span>
        <SourceChips refs={parseRef(a.page, baseFile).map((r) => ({ ...r, quote: str(a.quote) }))} />
        <PlaceLink place={place} />
      </div>
    </div>
      {shown && expandable && (
        <div className="amb-body">
          {showIssue && <p className="amb-full">{issue}</p>}
          {a.quote && <blockquote className="amb-quote">{a.quote}</blockquote>}
        </div>
      )}
    </li>
  )
}

/** Points to check in the tender: one list (unclear clauses, then items to read), id="points" for focus links. */
export default function Review({ embedded = false }) {
  const { view, focus } = useAnalysis()
  const rv = view.review
  const baseFile = view.documents.base.length === 1 ? view.documents.base[0] : null
  const places = usePlaces()
  const intro = 'Clauses that are unclear or conflict with each other, and extracted items worth reading on the source page before VGIL relies on them. Where a point affects a requirement, it links there.'
  const total = rv.ambiguities.length + rv.items.length

  useEffect(() => {
    if (focus !== 'points') return
    const t = window.setTimeout(() => document.getElementById('points')?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 80)
    return () => window.clearTimeout(t)
  }, [focus])

  return (
    <div className="section review-section">
      {embedded ? (
        <div className="section-heading">
          <h2>Points to check in the tender{total > 0 && <span className="count">{total}</span>}</h2>
          <p>{intro}</p>
          {total > 0 && <p className="pt-counts">{rv.ambiguities.length} unclear or conflicting · {rv.items.length} to read on the source page</p>}
        </div>
      ) : <Lead>{intro}</Lead>}

      <Card id="points" className={`points-card ${focus === 'points' ? 'is-focused' : ''}`}>
        {total === 0 ? (
          <Empty>No unclear or contradictory clauses were flagged, and no items need reading on the source page.</Empty>
        ) : (
          <ul className="amb-list points-list">
            {rv.ambiguities.map((a, i) => <AmbiguityItem key={`amb-${i}`} a={a} index={i} baseFile={baseFile} place={places[`amb-${i}`]} />)}
            {rv.items.map((it) => <ItemRow key={it.key} it={it} place={places[it.key]} />)}
          </ul>
        )}
      </Card>
    </div>
  )
}

/** Our automatic checks on the extraction (gaps, consistency log, adjustments). Shown inside "Technical notes". */
export function ReviewCheckNotes() {
  const { view, sectionHref } = useAnalysis()
  const rv = view.review
  const hasLog = rv.warnings.length > 0 || rv.notes.length > 0 || rv.droppedRows.length > 0 || Object.keys(rv.nulled).length > 0
  if (!rv.gaps.length && !hasLog) return null
  return (
    <div className="tn-block">
      {rv.gaps.length > 0 && (
        <div className="tn-part">
          <h4 className="sub-head">Areas that may hold more detail</h4>
          <p className="tn-intro">An automatic check thinks the tender may contain clauses not shown in this analysis. Read these parts of the tender to be sure. The check&apos;s own wording is kept as written.</p>
          <ul className="gap-list">
            {rv.gaps.map((g, i) => (
              <li key={i}><Chip tone="muted">{humanize(g.section)}</Chip><span>{g.text}</span></li>
            ))}
          </ul>
        </div>
      )}

      {hasLog && (
        <div className="tn-part">
          <h4 className="sub-head">Automatic consistency checks{rv.warnings.length ? ` (${rv.warnings.length})` : ''}</h4>
          <p className="tn-intro">Notes from the checks that compare the extracted figures with each other and with the tender text.</p>
          {Object.entries(rv.warningGroups).map(([check, list]) => (
            <Disclosure
              key={check}
              summary={<><span>{humanize(check)}</span><span className="count">{list.length}</span>{list.some((w) => w.severity === 'blocking') && <Chip tone="bad">blocking</Chip>}</>}
            >
              <ul className="plain small">
                {list.map((w, i) => (
                  <li key={i} className={w.severity === 'blocking' ? 'tone-text-bad strong' : ''}>
                    {w.row && (
                      <>
                        <a href={sectionHref(String(w.row).startsWith('TQ') ? 'technical' : view.eligibility.rows.find((r) => r.id === w.row)?.stage === 'bid' ? 'eligibility' : 'conditions', w.row)}>
                          Open item
                        </a>{' · '}
                      </>
                    )}
                    {w.message}
                  </li>
                ))}
              </ul>
            </Disclosure>
          ))}
          {rv.notes.length > 0 && (
            <>
              <h4 className="sub-head">Adjustments made to the extracted data</h4>
              <ul className="plain small">{rv.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
            </>
          )}
          {Object.keys(rv.nulled).length > 0 && (
            <>
              <h4 className="sub-head">Fields removed because the tender text did not confirm them</h4>
              <Value v={rv.nulled} />
            </>
          )}
          {rv.droppedRows.length > 0 && (
            <Disclosure summary={`Rows removed as duplicates or unconfirmed (${rv.droppedRows.length})`}>
              <Value v={rv.droppedRows} />
            </Disclosure>
          )}
        </div>
      )}
    </div>
  )
}
