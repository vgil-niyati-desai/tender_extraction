import { useEffect, useMemo, useState } from 'react'
import { humanize, str } from '../lib/format.js'
import { placePoints } from '../lib/bid.js'
import { changeLine } from '../lib/display.js'
import {
  Disclosure, Empty, Icon, Lead, Segmented, SourceChips, useAnalysis, Value,
} from '../components/ui.jsx'
import { PointsList, PointsMarker } from './Technical.jsx'

const KIND_LABEL = { date: 'Date', eligibility: 'Eligibility', technical: 'Technical', text: 'Other' }

const pageNo = (p) => {
  const m = String(p ?? '').match(/\d+/)
  return m ? Number(m[0]) : null
}

/** Points placed on a requirement (subject), each pinned to the change whose document and page it cites, else the latest one. */
function pointsByChange(bySubject, subjectOf) {
  const out = {}
  for (const [id, points] of Object.entries(bySubject || {})) {
    const s = subjectOf(id)
    if (!s?.steps?.length) continue
    for (const p of points) {
      const ref = p.refs?.[0]
      const sameFile = s.steps.filter((st) => ref?.file && st.file === ref.file)
      const st = sameFile.find((x) => ref.page && pageNo(x.page) === Number(ref.page)) || sameFile.at(-1) || s.steps.at(-1)
      ;(out[st.idx] ||= []).push(p)
    }
  }
  return out
}

/** Pre-bid reply documents: by the role the pipeline gave the file, else a reply-table file named like one. */
function prebidDocs(am) {
  const byRole = am.docs.filter((d) => d.role === 'prebid_replies' && d.changes.length)
  if (byRole.length) return byRole
  return am.docs.filter((d) => d.changes.length && d.changes.every((c) => c.extractedBy === 'qa_rows')
    && /pre[-_\s]?bid|quer(y|ies)|clarification/i.test(d.file || ''))
}

function stepRefs(step) {
  if (!step.file) return []
  const page = step.page ? Number(String(step.page).replace(/\D+/g, '')) || null : null
  return [{ file: step.file, page, label: `${step.file}${step.page ? ` ${step.page}` : ''}`, quote: step.after }]
}

function docCodeOf(doc, docsObj) {
  if (!doc) return 'A?'
  return (doc.file && docsObj?.codeOf(doc.file)) || `A${doc.n}`
}

function pageText(p) {
  if (!p) return ''
  const s = String(p).trim()
  return /^\d+$/.test(s) ? `p.${s}` : s
}

/**
 * The one line for a change: LLMThing's "what changed" when present; otherwise the deterministic before → after,
 * prefixed with what it is about (the requirement or date it changes, else a short clause name) so the line stands alone.
 */
function lineFor(display, change, subject) {
  const line = changeLine(display, change)
  if (str(display?.changes?.[String(change?.idx)]?.what_changed)) return line
  let clause = str(change?.clause).replace(/\s+/g, ' ').trim()
  if (clause.length < 4 || !/[a-z]{3}/i.test(clause)) clause = ''
  else if (clause === clause.toUpperCase()) clause = clause.toLowerCase().replace(/[a-z]/, (ch) => ch.toUpperCase())
  const about = subject && subject.kind !== 'text' ? str(subject.title) : clause.length <= 48 ? clause : ''
  if (!about || line.toLowerCase().startsWith(about.toLowerCase())) return line
  return `${about}: ${line}`
}

/** Area pill for a change; "Other" adds nothing to the line, so it is left out. */
const areaOf = (s, c) => {
  const a = s ? KIND_LABEL[s.kind] : humanize(c.impact)
  return a && a !== 'Other' ? a : null
}

/** Clause / page / history line shown at the top of an opened change. */
function ChangeWhere({ code, file, clause, page, extra }) {
  return (
    <div className="chg-head">
      {code && <span className="chg-code" title={file || ''}>{code}</span>}
      <span className="chg-where">
        {[clause, pageText(page)].filter(Boolean).join(' · ') || 'Clause not named'}
      </span>
      {extra}
    </div>
  )
}

function OriginalBox({ text, added, label = 'Original' }) {
  return (
    <div className="chg-box chg-before">
      <span className="field-label chg-box-label">{label}</span>
      {added
        ? <p className="chg-text">Not in the original tender. Added by this amendment.</p>
        : <p className="chg-text">{text || '—'}</p>}
    </div>
  )
}

function AfterBox({ text, label = 'Changed to', quiet = false }) {
  return (
    <div className={`chg-box ${quiet ? 'chg-step' : 'chg-after'}`}>
      <span className="field-label chg-box-label">{label}</span>
      <p className="chg-text">{text || '—'}</p>
    </div>
  )
}

function Pair({ before, after }) {
  return (
    <div className="chg-pair">
      {before}
      <span className="chg-arrow" aria-hidden="true"><Icon name="chevron" size={16} /></span>
      {after}
    </div>
  )
}

/**
 * One change as one line ("what changed"), the boxes and detail on expand. `as` is the list element so the
 * completeness markers (data-item / data-step) sit on the <li>. Print view renders every line opened.
 */
function ChangeLine({ line, area, tag, refs, points, defaultOpen = false, className = '', liProps, children }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(defaultOpen)
  const shown = open || printAll
  const toggle = () => setOpen(!open)
  return (
    <li className={`chg-line-item ${shown ? 'open' : ''} ${className}`} {...liProps}>
      <div
        className="chg-row"
        role="button"
        tabIndex={0}
        aria-expanded={shown}
        onClick={toggle}
        onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); toggle() } }}
      >
        <span className="chg-row-main">
          {area && <span className="chg-area">{area}</span>}
          <span className="chg-row-text" title={shown ? undefined : line}>{line || 'Change'}</span>
          {tag}
          {!shown && points?.length > 0 && <PointsMarker n={points.length} />}
        </span>
        <span className="chg-row-side"><SourceChips refs={refs} max={1} /></span>
        <Icon name="chevron" size={16} className="chg-chev" />
      </div>
      {shown && <div className="chg-body">{children}</div>}
    </li>
  )
}

function ByDocument({ docs, docsObj, subjectOf, showHistory, changePoints, display, openAll }) {
  return (
    <div className="chg-docs">
      {docs.map((d) => {
        const code = docCodeOf(d, docsObj)
        return (
          <section key={d.n} className="card chg-doc">
            <header className="chg-doc-head">
              <span className="chg-code chg-code-lg" title={d.file || ''}>{code}</span>
              <div className="chg-doc-title">
                <h3>{d.file || 'Changes without a named document'}</h3>
                <p>
                  {[
                    d.roleLabel,
                    d.published ? `published ${d.published}` : '',
                    d.changes.length ? `${d.changes.length} ${d.changes.length === 1 ? 'change' : 'changes'}` : '',
                  ].filter(Boolean).join(' · ')}
                </p>
              </div>
            </header>
            {d.changes.length === 0 ? (
              <p className="chg-none">
                {d.role === 'notice' ? 'Notice document. Used for tender details only; it changes no clause.' : 'No clause changes recorded from this document.'}
              </p>
            ) : (
              <ol className="chg-list">
                {d.changes.map((c) => {
                  const s = subjectOf(c.subject)
                  const area = areaOf(s, c)
                  const many = s && s.steps.length > 1
                  const points = changePoints?.[c.idx]
                  return (
                    <ChangeLine
                      key={`${c.key}-${openAll}`}
                      defaultOpen={openAll}
                      className="chg"
                      liProps={{ 'data-item': `chg:${c.idx}` }}
                      line={lineFor(display, c, s)}
                      area={area}
                      refs={stepRefs(c)}
                      points={points}
                    >
                      <ChangeWhere
                        code={code}
                        file={c.file}
                        clause={c.clause}
                        page={c.page}
                        extra={many && showHistory ? (
                          <button type="button" className="action-link chg-link" onClick={() => showHistory(s.id)}>
                            Changed {s.steps.length} times · history
                          </button>
                        ) : null}
                      />
                      <Pair
                        before={<OriginalBox text={c.before} added={c.before === null || c.before === undefined} />}
                        after={<AfterBox text={c.after} />}
                      />
                      {points?.length > 0 && <PointsList points={points} />}
                    </ChangeLine>
                  )
                })}
              </ol>
            )}
          </section>
        )
      })}
    </div>
  )
}

function SubjectCard({ s, docs, docsObj, focused, rowHref, points, display, openAll }) {
  const live = s.steps.map((_, i) => !s.steps.slice(i + 1).some((x) => !x.confirms))
  return (
    <article id={`subject-${s.id}`} className={`card chg-subject ${focused ? 'focused' : ''}`}>
      <header className="chg-subject-head">
        <div className="chg-subject-title">
          <span className="chg-area">{KIND_LABEL[s.kind]}</span>
          <h3>{s.title}</h3>
        </div>
        <p className="chg-subject-meta">
          {s.clause && s.title !== s.clause && <>{s.clause} · </>}
          {s.steps.length} {s.steps.length === 1 ? 'change' : 'changes'} in {s.docs.length} {s.docs.length === 1 ? 'document' : 'documents'}
          {s.rowId && <> · <a href={rowHref(s)}>Open the requirement</a></>}
        </p>
        {points?.length > 0 && <p className="chg-subject-points"><PointsMarker n={points.length} /></p>}
      </header>
      <ol className="chg-list chg-steps-list">
        {s.steps.map((st, i) => {
          const d = docs.find((x) => x.n === st.doc)
          const code = docCodeOf(d, docsObj)
          const current = live[i] && i === s.steps.length - 1
          const before = i === 0 ? st.before : s.steps[i - 1].after
          const added = i === 0 && (s.added || st.before === null || st.before === undefined)
          return (
            <ChangeLine
              key={`${st.key}-${openAll}`}
              defaultOpen={openAll}
              className={`chg-step-item ${current ? 'is-current' : ''}`}
              liProps={{ 'data-step': `chg:${st.idx}` }}
              line={st.confirms ? `Restates the earlier change: ${changeLine(display, st)}` : changeLine(display, st)}
              area={st.file ? null : <span className="chg-code" title="">{code}</span>}
              tag={current ? <span className="chg-now">Applies now</span> : null}
              refs={stepRefs(st)}
            >
              <ChangeWhere code={code} clause={[d?.roleLabel, st.clause].filter(Boolean).join(' · ')} page={st.page} file={st.file} />
              <Pair
                before={<OriginalBox text={before} added={added} label={i === 0 ? 'Original' : 'Before this change'} />}
                after={(
                  <AfterBox
                    label={current ? 'Applies now' : i === 0 ? 'Changed to' : 'Then'}
                    quiet={!current}
                    text={st.confirms ? `Restates the earlier change: ${st.after}` : st.after}
                  />
                )}
              />
            </ChangeLine>
          )
        })}
      </ol>
      {s.metaDiffers && (
        <p className="chg-quiet">The tender details list {s.metaCurrent}; the latest amendment entry reads {s.current}.</p>
      )}
      <PointsList points={points} />
    </article>
  )
}

/** Replies in the pre-bid document that changed the tender, each with what happened to it afterwards. */
function PrebidReplies({ docs, allDocs, docsObj, subjectOf, showHistory, display, openAll }) {
  const { openSource } = useAnalysis()
  return (
    <div className="chg-docs">
      {docs.map((d) => {
        const code = docCodeOf(d, docsObj)
        return (
          <section key={d.n} className="card chg-doc pb-doc">
            <header className="chg-doc-head">
              <span className="chg-code chg-code-lg" title={d.file || ''}>{code}</span>
              <div className="chg-doc-title">
                <h3>Pre-bid replies that changed the tender</h3>
                <p>
                  {d.changes.length} {d.changes.length === 1 ? 'reply' : 'replies'} in {d.file}
                  {d.published ? `, published ${d.published}` : ''}. The bidders' questions are in that document.
                </p>
              </div>
              {d.file && (
                <button type="button" className="btn small ghost" onClick={() => openSource({ file: d.file, page: 1, label: d.file })}>
                  <Icon name="file" size={14} />Open the replies
                </button>
              )}
            </header>
            <ol className="chg-list pb-list">
              {d.changes.map((c) => {
                const s = subjectOf(c.subject)
                const others = s ? s.steps.filter((st) => st.doc !== c.doc) : []
                const area = areaOf(s, c)
                return (
                  <ChangeLine
                    key={`${c.key}-${openAll}`}
                    defaultOpen={openAll}
                    className="pb-item"
                    line={lineFor(display, c, s)}
                    area={area}
                    refs={stepRefs(c)}
                  >
                    <ChangeWhere code={code} file={c.file} clause={c.clause} page={c.page} />
                    <Pair
                      before={<OriginalBox text={c.before} added={c.before === null || c.before === undefined} label="Before the reply" />}
                      after={<AfterBox text={c.after} label="Reply changed it to" />}
                    />
                    {others.length > 0 && (
                      <p className="pb-follow">
                        <Icon name="history" size={13} />
                        <span>
                          {'Also changed in '}
                          {others.map((st, k) => {
                            const od = allDocs.find((x) => x.n === st.doc)
                            return (
                              <span key={st.key}>
                                {k > 0 && ', '}
                                <span className="chg-code" title={st.file || ''}>{docCodeOf(od, docsObj)}</span>
                                {' '}{[od?.roleLabel, st.clause].filter(Boolean).join(', ')}
                              </span>
                            )
                          })}
                        </span>
                        {showHistory && <button type="button" className="action-link chg-link" onClick={() => showHistory(s.id)}>See the history</button>}
                      </p>
                    )}
                  </ChangeLine>
                )
              })}
            </ol>
          </section>
        )
      })}
    </div>
  )
}

export default function Amendments() {
  const { view, focus, printAll, sectionHref, display } = useAnalysis()
  const am = view.amendments
  const [tab, setTab] = useState('documents')
  const [openAll, setOpenAll] = useState(false)

  useEffect(() => {
    if (!focus) return
    setTab('requirement')
    const t = window.setTimeout(() => document.getElementById(`subject-${focus}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 80)
    return () => window.clearTimeout(t)
  }, [focus])

  const subjectById = useMemo(() => new Map(am.subjects.map((s) => [s.id, s])), [am.subjects])
  const bySubject = useMemo(() => placePoints(view).bySubject, [view])
  const changePoints = useMemo(() => pointsByChange(bySubject, (id) => subjectById.get(id)), [bySubject, subjectById])
  const replyDocs = useMemo(() => prebidDocs(am), [am])
  const nReplies = replyDocs.reduce((n, d) => n + d.changes.length, 0)
  const changedDocs = am.docs.filter((d) => d.changes.length > 0)

  const rowHref = (s) => sectionHref(
    s.rowKind === 'tq' ? 'technical' : view.eligibility.rows.find((r) => r.id === s.rowId)?.stage === 'bid' ? 'eligibility' : 'conditions',
    s.rowId,
  )
  const showHistory = (id) => {
    setTab('requirement')
    window.setTimeout(() => document.getElementById(`subject-${id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 40)
  }

  const nChanges = am.changes.length
  const nDocs = changedDocs.length

  return (
    <div className="section">
      <Lead>
        What the corrigenda, addenda and pre-bid replies changed in this tender: what the tender first said, what each document changed it to, and what applies now.
      </Lead>

      {am.docs.length === 0 && am.changes.length === 0 ? (
        <Empty>No amendments: no corrigendum, addendum, or pre-bid reply was part of this tender.</Empty>
      ) : (
        <>
          <div className="chg-summary">
            <p className="chg-summary-line">
              <strong>{nChanges} {nChanges === 1 ? 'change' : 'changes'}</strong> across {nDocs} {nDocs === 1 ? 'document' : 'documents'}
              {am.subjects.length > 0 && <span className="chg-summary-sub"> · {am.subjects.length} {am.subjects.length === 1 ? 'requirement' : 'requirements'} affected</span>}
            </p>
            {!printAll && (
              <div className="chg-tools">
                <button type="button" className="btn small ghost" onClick={() => setOpenAll(!openAll)}>
                  {openAll ? 'Collapse all' : 'Expand all'}
                </button>
              <Segmented
                label="Group changes"
                value={tab}
                onChange={setTab}
                small
                options={[
                  { key: 'documents', label: 'By document' },
                  { key: 'requirement', label: 'By requirement' },
                  ...(nReplies ? [{ key: 'prebid', label: 'Pre-bid replies', count: nReplies }] : []),
                ]}
              />
              </div>
            )}
          </div>

          {(printAll || tab === 'documents') && (
            <ByDocument
              docs={am.docs}
              docsObj={view.docs}
              subjectOf={(id) => subjectById.get(id)}
              showHistory={printAll ? null : showHistory}
              changePoints={changePoints}
              display={display}
              openAll={openAll}
            />
          )}

          {!printAll && tab === 'prebid' && nReplies > 0 && (
            <PrebidReplies docs={replyDocs} allDocs={am.docs} docsObj={view.docs} subjectOf={(id) => subjectById.get(id)} showHistory={showHistory} display={display} openAll={openAll} />
          )}

          {(printAll || tab === 'requirement') && (
            <div className="chg-subjects">
              {am.subjects.map((s) => (
                <SubjectCard key={s.id} s={s} docs={am.docs} docsObj={view.docs} focused={focus === s.id} rowHref={rowHref} points={bySubject[s.id]} display={display} openAll={openAll} />
              ))}
              {!am.subjects.length && <Empty>No requirement-level changes recorded.</Empty>}
            </div>
          )}

          {am.dropped.length > 0 && (
            <Disclosure summary={`Restatements and “no change” replies not counted as changes (${am.dropped.length})`}>
              <Value v={am.dropped} />
            </Disclosure>
          )}
        </>
      )}
    </div>
  )
}
