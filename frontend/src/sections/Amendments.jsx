import { useEffect, useMemo, useState } from 'react'
import { humanize, truncate } from '../lib/format.js'
import {
  Card, CheckFlag, Chip, Disclosure, Empty, Icon, Lead, Segmented, SourceChips, useAnalysis, Value,
} from '../components/ui.jsx'

const KIND_LABEL = { date: 'Date', eligibility: 'Eligibility', technical: 'Technical', text: 'Other' }
const KIND_TONE = { date: 'info', eligibility: 'ok', technical: 'amend', text: 'muted' }

function stepRefs(step) {
  if (!step.file) return []
  const page = step.page ? Number(String(step.page).replace(/\D+/g, '')) || null : null
  return [{ file: step.file, page, label: `${step.file}${step.page ? ` ${step.page}` : ''}`, quote: step.after }]
}

function docCodeOf(doc, docsObj) {
  if (!doc) return 'A?'
  return (doc.file && docsObj?.codeOf(doc.file)) || `A${doc.n}`
}

function SubjectCard({ s, docs, docsObj, focused, rowHref, rowTitle }) {
  const superseded = s.steps.map((_, i) => s.steps.slice(i + 1).some((x) => !x.confirms))
  return (
    <article id={`subject-${s.id}`} className={`subject ${focused ? 'focused' : ''}`}>
      <header className="subject-head">
        <div>
          <div className="subject-title">
            <Chip tone={KIND_TONE[s.kind]}>{KIND_LABEL[s.kind]}</Chip>
            <h4>{s.title}</h4>
          </div>
          <p className="small muted" style={{ marginTop: 2 }}>
            {s.steps.length} {s.steps.length === 1 ? 'entry' : 'entries'} across {s.docs.length} {s.docs.length === 1 ? 'document' : 'documents'}
            {s.clause && s.title !== s.clause && <> · {s.clause}</>}
          </p>
        </div>
        <div className="subject-links">
          {s.rowId && (
            <a className="btn small ghost" href={rowHref(s)}>
              <Icon name="arrow" size={13} />Open {rowTitle || 'affected criterion'}
            </a>
          )}
          {s.review > 0 && <Chip tone="warn" icon="flag">{s.review} to check</Chip>}
        </div>
      </header>
      <ol className="ladder">
        <li className="rung rung-original">
          <span className="rung-tag">Original</span>
          <div className="rung-body">
            {s.added
              ? <p className="muted">Not in the original RFP — added by an amendment.</p>
              : <p className="struck">{s.original}</p>}
          </div>
        </li>
        {s.steps.map((st, i) => {
          const d = docs.find((x) => x.n === st.doc)
          const code = docCodeOf(d, docsObj)
          return (
            <li key={st.key} className={`rung ${!superseded[i] ? 'rung-current' : ''}`} data-step={`chg:${st.idx}`}>
              <span className="rung-tag">
                <span className={`doc-code role-${d?.role || 'amendment'}`} title={d?.file || ''}>{code}</span>
              </span>
              <div className="rung-body">
                <div className="rung-meta">
                  <strong title={st.file || ''}>{d?.roleLabel || 'Amendment'}</strong>
                  {st.clause && <span className="muted">· {st.clause}</span>}
                  <SourceChips refs={stepRefs(st)} />
                  <CheckFlag confidence={st.confidence} inline />
                </div>
                {st.confirms ? (
                  <p className="confirms">
                    <Icon name="check" size={13} />Restates the change above: <span className={superseded[i] ? 'struck' : ''}>{st.after}</span>
                  </p>
                ) : (
                  <>
                    {i > 0 && st.before && !s.steps[i - 1].confirms && st.before !== s.steps[i - 1].after && (
                      <p className="small muted">Quoted prior wording: {st.before}</p>
                    )}
                    <p className={superseded[i] ? 'struck' : ''}>{st.after}</p>
                  </>
                )}
              </div>
            </li>
          )
        })}
        <li className="rung rung-final">
          <span className="rung-tag">Current</span>
          <div className="rung-body">
            <p className="value-final">{s.metaCurrent || s.current}</p>
            {s.metaDiffers && (
              <p className="banner warn small" style={{ marginTop: 6 }}>
                <Icon name="alert" size={13} />
                <span>The tender details state {s.metaCurrent}, while the latest amendment entry states {s.current}. Verify both pages.</span>
              </p>
            )}
          </div>
        </li>
      </ol>
    </article>
  )
}

function ByDocument({ docs, docsObj, subjects }) {
  const { sectionHref } = useAnalysis()
  return (
    <div className="doc-timeline">
      {docs.map((d) => {
        const code = docCodeOf(d, docsObj)
        return (
          <section key={d.n} className="doc-node">
            <div className="doc-marker"><span className={`doc-code role-${d.role}`}>{code}</span></div>
            <div className="doc-card">
              <header>
                <div>
                  <h4>{d.file || 'Changes without a named document'}</h4>
                  <p className="small muted">{d.roleLabel}{d.published ? ` · published ${d.published}` : ''}</p>
                </div>
                <Chip tone={d.changes.length ? 'amend' : 'muted'}>{d.changes.length} {d.changes.length === 1 ? 'change' : 'changes'}</Chip>
              </header>
              {d.changes.length === 0 ? (
                <p className="small muted">
                  {d.role === 'notice' ? 'Notice document — used for tender details only; no clause amendments.' : 'No clause changes recorded from this document.'}
                </p>
              ) : (
                <div className="table-wrap">
                  <table className="grid">
                    <thead>
                      <tr><th>Clause</th><th>Original (before)</th><th>Amended (after)</th><th>Area</th><th>Source</th><th /></tr>
                    </thead>
                    <tbody>
                      {d.changes.map((c) => (
                        <tr key={c.key} data-item={`chg:${c.idx}`} className={c.confidence?.status === 'review' ? 'is-review' : ''}>
                          <td className="small strong">{c.clause || '—'}</td>
                          <td><span className="struck">{c.before ?? <span className="muted">(added)</span>}</span></td>
                          <td>
                            <div className="strong">{c.after}</div>
                            <CheckFlag confidence={c.confidence} inline />
                          </td>
                          <td><Chip tone="muted">{humanize(c.impact)}</Chip></td>
                          <td><SourceChips refs={stepRefs(c)} /></td>
                          <td>
                            {subjects.find((s) => s.id === c.subject)?.steps.length > 1 && (
                              <a className="small" href={sectionHref('amendments', c.subject)}>Timeline</a>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        )
      })}
    </div>
  )
}

export default function Amendments() {
  const { view, focus, printAll, sectionHref, openSource } = useAnalysis()
  const am = view.amendments
  const [tab, setTab] = useState('history')
  const [impact, setImpact] = useState('all')

  useEffect(() => {
    if (!focus) return
    setTab('history')
    setImpact('all')
    const t = window.setTimeout(() => document.getElementById(`subject-${focus}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 80)
    return () => window.clearTimeout(t)
  }, [focus])

  const kinds = useMemo(() => {
    const c = {}
    for (const s of am.subjects) c[s.kind] = (c[s.kind] || 0) + 1
    return c
  }, [am.subjects])

  const subjects = impact === 'all' ? am.subjects : am.subjects.filter((s) => s.kind === impact)
  const rowTitleOf = (s) => {
    if (!s.rowId) return ''
    if (s.rowKind === 'tq') return 'technical criterion'
    const row = view.eligibility.rows.find((r) => r.id === s.rowId)
    return row?.title || 'requirement'
  }
  const rowHref = (s) => sectionHref(
    s.rowKind === 'tq' ? 'technical' : view.eligibility.rows.find((r) => r.id === s.rowId)?.stage === 'bid' ? 'eligibility' : 'conditions',
    s.rowId,
  )

  return (
    <div className="section">
      <Lead>Every corrigendum, addendum, and pre-bid response in order: summary of all changes, then full original → amendment → current timeline for each item.</Lead>

      {am.docs.length === 0 && am.changes.length === 0 ? (
        <Empty>No amendments: no corrigendum, addendum, or pre-bid reply was part of this tender.</Empty>
      ) : (
        <>
          {/* Document sequence & legend */}
          <ol className="doc-strip" aria-label="Order of documents">
            {view.docs.legend.map((d) => {
              const amDoc = am.docs.find((x) => x.file === d.file)
              return (
                <li key={d.code + d.file} className="doc-step">
                  <button
                    type="button"
                    className={`doc-code role-${d.role}`}
                    style={{ cursor: 'pointer' }}
                    title={`Open ${d.file}`}
                    onClick={() => openSource({ file: d.file, page: 1, label: d.file })}
                  >
                    {d.code}
                  </button>
                  <span>
                    <strong title={d.file}>{d.file}</strong>
                    <small>
                      {d.label}
                      {amDoc ? ` · ${amDoc.changes.length} ${amDoc.changes.length === 1 ? 'change' : 'changes'}` : ''}
                      {d.published ? ` · ${d.published}` : ''}
                    </small>
                  </span>
                </li>
              )
            })}
          </ol>

          {/* Summary table at top */}
          {am.subjects.length > 0 && (
            <Card title="Summary of changes" count={am.subjects.length} sub="Original requirement vs current applicable value">
              <div className="table-wrap">
                <table className="grid">
                  <thead>
                    <tr><th>Area</th><th>Item changed</th><th>Original → Current applicable</th><th>Docs</th><th /></tr>
                  </thead>
                  <tbody>
                    {am.subjects.map((s) => (
                      <tr key={s.id}>
                        <td><Chip tone={KIND_TONE[s.kind]}>{KIND_LABEL[s.kind]}</Chip></td>
                        <td>
                          <strong>{s.title}</strong>
                          {s.clause && s.clause !== s.title && <div className="small muted">{s.clause}</div>}
                        </td>
                        <td>
                          {!s.added && s.original && (
                            <div className="small struck" style={{ marginBottom: 3 }}>{truncate(s.original, 120)}</div>
                          )}
                          <div className="strong">{truncate(s.metaCurrent || s.current, 150)}</div>
                        </td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                            {s.docs.map((n) => {
                              const d = am.docs.find((x) => x.n === n)
                              return <span key={n} className={`doc-code role-${d?.role || 'amendment'}`} title={d?.file || ''}>{docCodeOf(d, view.docs)}</span>
                            })}
                          </div>
                        </td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          {!printAll && (
                            <a
                              className="small"
                              href={sectionHref('amendments', s.id)}
                              onClick={(e) => {
                                e.preventDefault()
                                setTab('history')
                                setImpact('all')
                                window.setTimeout(() => document.getElementById(`subject-${s.id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 30)
                              }}
                            >
                              Timeline ↓
                            </a>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {!printAll && (
            <div className="unified-toolbar">
              <Segmented
                label="View"
                value={tab}
                onChange={setTab}
                small
                options={[
                  { key: 'history', label: 'Timeline by item', count: am.subjects.length },
                  { key: 'documents', label: 'By document', count: am.docs.length },
                ]}
              />
              {tab === 'history' && (
                <Segmented
                  label="Area"
                  value={impact}
                  onChange={setImpact}
                  small
                  options={[
                    { key: 'all', label: 'All' },
                    ...['date', 'eligibility', 'technical', 'text'].filter((k) => kinds[k]).map((k) => ({ key: k, label: KIND_LABEL[k], count: kinds[k] })),
                  ]}
                />
              )}
            </div>
          )}

          {(printAll || tab === 'history') && (
            <div className="subjects">
              {subjects.map((s) => (
                <SubjectCard
                  key={s.id}
                  s={s}
                  docs={am.docs}
                  docsObj={view.docs}
                  focused={focus === s.id}
                  rowHref={rowHref}
                  rowTitle={rowTitleOf(s)}
                />
              ))}
              {!subjects.length && <Empty>No changes in this category.</Empty>}
            </div>
          )}

          {(printAll || tab === 'documents') && <ByDocument docs={am.docs} docsObj={view.docs} subjects={am.subjects} />}

          {am.dropped.length > 0 && (
            <Disclosure summary={`Restatements & “no change” replies excluded from changes (${am.dropped.length})`}>
              <Value v={am.dropped} />
            </Disclosure>
          )}
        </>
      )}
    </div>
  )
}
