import { useEffect, useMemo, useState } from 'react'
import { humanize } from '../lib/format.js'
import {
  Disclosure, Empty, Icon, Lead, Segmented, SourceChips, useAnalysis, Value,
} from '../components/ui.jsx'

const KIND_LABEL = { date: 'Date', eligibility: 'Eligibility', technical: 'Technical', text: 'Other' }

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

function ByDocument({ docs, docsObj, subjectOf, showHistory }) {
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
                          <button type="button" className="chg-link" onClick={() => showHistory(s.id)}>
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

function SubjectCard({ s, docs, docsObj, focused, rowHref }) {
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
    </article>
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
            />
          )}

          {(printAll || tab === 'requirement') && (
            <div className="chg-subjects">
              {am.subjects.map((s) => (
                <SubjectCard key={s.id} s={s} docs={am.docs} docsObj={view.docs} focused={focus === s.id} rowHref={rowHref} />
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
