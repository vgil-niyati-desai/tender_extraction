import { useEffect, useMemo, useState } from 'react'
import { humanize } from '../lib/format.js'
import { placePoints } from '../lib/bid.js'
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

/** Header line of one change: area pill, document code, clause and page, source chip. */
function ChangeHead({ area, code, file, clause, page, refs, extra }) {
  return (
    <div className="chg-head">
      {area && <span className="chg-area">{area}</span>}
      <span className="chg-code" title={file || ''}>{code}</span>
      <span className="chg-where">
        {[clause, pageText(page)].filter(Boolean).join(' · ') || 'Clause not named'}
      </span>
      <SourceChips refs={refs} />
      {extra}
    </div>
  )
}

function OriginalBox({ text, added }) {
  return (
    <div className="chg-box chg-before">
      <span className="field-label chg-box-label">Original</span>
      {added
        ? <p className="chg-text">Not in the original tender. Added by this amendment.</p>
        : <p className="chg-text">{text || '—'}</p>}
    </div>
  )
}

function ChangePoints({ points }) {
  const { printAll } = useAnalysis()
  const [open, setOpen] = useState(false)
  if (!points?.length) return null
  const shown = open || printAll
  return (
    <div className="chg-points">
      {!printAll && <PointsMarker n={points.length} onClick={() => setOpen(!open)} />}
      {shown && <PointsList points={points} label={printAll ? 'Points to check' : null} />}
    </div>
  )
}

function ByDocument({ docs, docsObj, subjectOf, showHistory, changePoints }) {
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
                  const area = s ? KIND_LABEL[s.kind] : humanize(c.impact)
                  const many = s && s.steps.length > 1
                  return (
                    <li key={c.key} className="chg" data-item={`chg:${c.idx}`}>
                      <ChangeHead
                        area={area}
                        code={code}
                        file={c.file}
                        clause={c.clause}
                        page={c.page}
                        refs={stepRefs(c)}
                        extra={many && showHistory ? (
                          <button type="button" className="action-link chg-link" onClick={() => showHistory(s.id)}>
                            Changed {s.steps.length} times · history
                          </button>
                        ) : null}
                      />
                      <div className="chg-pair">
                        <OriginalBox text={c.before} added={c.before === null || c.before === undefined} />
                        <span className="chg-arrow" aria-hidden="true"><Icon name="chevron" size={16} /></span>
                        <div className="chg-box chg-after">
                          <span className="field-label chg-box-label">Changed to</span>
                          <p className="chg-text">{c.after}</p>
                        </div>
                      </div>
                      <ChangePoints points={changePoints?.[c.idx]} />
                    </li>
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

function SubjectCard({ s, docs, docsObj, focused, rowHref, points }) {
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
      <div className="chg-pair chg-pair-history">
        <OriginalBox text={s.original} added={s.added} />
        <span className="chg-arrow" aria-hidden="true"><Icon name="chevron" size={16} /></span>
        <ol className="chg-steps">
          {s.steps.map((st, i) => {
            const d = docs.find((x) => x.n === st.doc)
            const code = docCodeOf(d, docsObj)
            const current = live[i] && i === s.steps.length - 1
            return (
              <li key={st.key} className={`chg-box ${current ? 'chg-after' : 'chg-step'}`} data-step={`chg:${st.idx}`}>
                <div className="chg-step-head">
                  <span className="field-label chg-box-label">
                    {current ? 'Applies now' : i === 0 ? 'Changed to' : 'Then'}
                  </span>
                  <span className="chg-step-meta">
                    <span className="chg-code" title={st.file || ''}>{code}</span>
                    <span className="chg-where">{[d?.roleLabel, st.clause, pageText(st.page)].filter(Boolean).join(' · ')}</span>
                    <SourceChips refs={stepRefs(st)} />
                  </span>
                </div>
                {st.confirms
                  ? <p className="chg-text">Restates the earlier change: {st.after}</p>
                  : <p className="chg-text">{st.after}</p>}
              </li>
            )
          })}
        </ol>
      </div>
      {s.metaDiffers && (
        <p className="chg-quiet">The tender details list {s.metaCurrent}; the latest amendment entry reads {s.current}.</p>
      )}
      <PointsList points={points} />
    </article>
  )
}

/** Replies in the pre-bid document that changed the tender, each with what happened to it afterwards. */
function PrebidReplies({ docs, allDocs, docsObj, subjectOf, showHistory }) {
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
            <ol className="pb-list">
              {d.changes.map((c) => {
                const s = subjectOf(c.subject)
                const others = s ? s.steps.filter((st) => st.doc !== c.doc) : []
                const area = s ? KIND_LABEL[s.kind] : humanize(c.impact)
                return (
                  <li key={c.key} className="pb-item">
                    <ChangeHead area={area} code={code} file={c.file} clause={c.clause} page={c.page} refs={stepRefs(c)} />
                    <div className="pb-pair">
                      <div className="pb-side">
                        <span className="field-label">Before the reply</span>
                        <p className="chg-text pb-before">{c.before === null || c.before === undefined ? 'Not in the original tender.' : (c.before || '—')}</p>
                      </div>
                      <span className="chg-arrow" aria-hidden="true"><Icon name="chevron" size={16} /></span>
                      <div className="pb-side">
                        <span className="field-label pb-after-label">Reply changed it to</span>
                        <p className="chg-text pb-after">{c.after}</p>
                      </div>
                    </div>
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
                  </li>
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
  const { view, focus, printAll, sectionHref } = useAnalysis()
  const am = view.amendments
  const [tab, setTab] = useState('documents')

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
            )}
          </div>

          {(printAll || tab === 'documents') && (
            <ByDocument
              docs={am.docs}
              docsObj={view.docs}
              subjectOf={(id) => subjectById.get(id)}
              showHistory={printAll ? null : showHistory}
              changePoints={changePoints}
            />
          )}

          {!printAll && tab === 'prebid' && nReplies > 0 && (
            <PrebidReplies docs={replyDocs} allDocs={am.docs} docsObj={view.docs} subjectOf={(id) => subjectById.get(id)} showHistory={showHistory} />
          )}

          {(printAll || tab === 'requirement') && (
            <div className="chg-subjects">
              {am.subjects.map((s) => (
                <SubjectCard key={s.id} s={s} docs={am.docs} docsObj={view.docs} focused={focus === s.id} rowHref={rowHref} points={bySubject[s.id]} />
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
