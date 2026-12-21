import { useEffect, useMemo, useState } from 'react'
import { humanize } from '../lib/format.js'
import { shortFile } from '../lib/sources.js'
import {
  Chip, ConfidenceMark, Disclosure, Empty, Icon, Panel, ReasonList, SectionHead, Segmented, SourceButton, useAnalysis, Value,
} from '../components/ui.jsx'

const KIND_LABEL = { date: 'Date', eligibility: 'Eligibility', technical: 'Technical', text: 'Other' }
const KIND_TONE = { date: 'accent', eligibility: 'ok', technical: 'violet', text: 'neutral' }

function stepRefs(step) {
  if (!step.file) return []
  const page = step.page ? Number(String(step.page).replace(/\D+/g, '')) || null : null
  return [{ file: step.file, page, label: `${step.file}${step.page ? ` ${step.page}` : ''}`, quote: step.after }]
}

function DocBadge({ n, docs }) {
  const d = docs.find((x) => x.n === n)
  return <span className={`doc-badge role-${d?.role || 'amendment'}`} title={d ? `${d.file} (${d.roleLabel})` : ''}>A{n}</span>
}

function Subject({ s, docs, focused, rowHref }) {
  // a value is superseded only by a later step that changes it (a restatement keeps it in force)
  const superseded = s.steps.map((_, i) => s.steps.slice(i + 1).some((x) => !x.confirms))
  return (
    <article id={`subject-${s.id}`} className={`subject ${focused ? 'focused' : ''}`}>
      <header className="subject-head">
        <div>
          <div className="subject-title">
            <Chip tone={KIND_TONE[s.kind]}>{KIND_LABEL[s.kind]}</Chip>
            <h4>{s.title}</h4>
          </div>
          <p className="small muted">
            {s.steps.length} {s.steps.length === 1 ? 'change' : 'changes'} in {s.docs.length} {s.docs.length === 1 ? 'document' : 'documents'}
            {s.clause && s.title !== s.clause && <> · clause “{s.clause}”</>}
          </p>
        </div>
        <div className="subject-links">
          {s.rowId && <a className="btn small ghost" href={rowHref(s)}><Icon name="arrow" size={13} />Go to {s.rowId}</a>}
          {s.review > 0 && <Chip tone="warn" icon="flag">{s.review} to review</Chip>}
        </div>
      </header>
      <ol className="ladder">
        <li className="rung rung-original">
          <span className="rung-tag">Original</span>
          <div className="rung-body">
            {s.added ? <p className="muted">Not in the original tender — added by an amendment.</p>
              : <p className="struck">{s.original}</p>}
            <span className="small muted">As quoted by {docs.find((d) => d.n === s.steps[0].doc)?.label || 'the amendment'}</span>
          </div>
        </li>
        {s.steps.map((st, i) => (
          <li key={st.key} className={`rung ${!superseded[i] ? 'rung-current' : ''} ${st.confirms ? 'rung-confirms' : ''}`} data-step={`chg:${st.idx}`}>
            <span className="rung-tag"><DocBadge n={st.doc} docs={docs} /></span>
            <div className="rung-body">
              <div className="rung-meta">
                <strong>{shortFile(st.file || 'No document named')}</strong>
                {st.clause && <span className="muted">· {st.clause}</span>}
                <SourceButton refs={stepRefs(st)} compact />
                <ConfidenceMark confidence={st.confidence} compact />
              </div>
              {st.confirms ? (
                <p className="confirms"><Icon name="check" size={13} />Restates the change above: <span className={superseded[i] ? 'struck' : ''}>{st.after}</span></p>
              ) : (
                <>
                  {i > 0 && st.before && !s.steps[i - 1].confirms && st.before !== s.steps[i - 1].after && (
                    <p className="small muted">Before (as this document quotes it): {st.before}</p>
                  )}
                  <p className={superseded[i] ? 'struck' : ''}>{st.after}</p>
                </>
              )}
              <ReasonList reasons={st.confidence?.reasons} />
            </div>
          </li>
        ))}
        <li className="rung rung-final">
          <span className="rung-tag">Current</span>
          <div className="rung-body">
            <p className="value-final">{s.metaCurrent || s.current}</p>
            {s.metaDiffers && <p className="notice small"><Icon name="alert" size={13} />The tender details give {s.metaCurrent}; the last amendment entry says {s.current}.</p>}
          </div>
        </li>
      </ol>
    </article>
  )
}

function ByDocument({ docs, subjects }) {
  const { sectionHref } = useAnalysis()
  return (
    <div className="doc-timeline">
      {docs.map((d) => (
        <section key={d.n} className="doc-node">
          <div className="doc-marker"><span className={`doc-badge role-${d.role}`}>A{d.n}</span></div>
          <div className="doc-card">
            <header>
              <div>
                <h4>{d.file || 'Changes with no document named'}</h4>
                <p className="small muted">{d.roleLabel}{d.published ? ` · published ${d.published}` : ''}{d.basis ? ` · order: ${d.basis}` : ''}</p>
              </div>
              <Chip tone={d.changes.length ? 'amend' : 'muted'}>{d.changes.length} {d.changes.length === 1 ? 'change' : 'changes'}</Chip>
            </header>
            {d.changes.length === 0 ? (
              <p className="small muted">{d.role === 'notice' ? 'A notice: used as a source of tender details only, so it records no changes.' : 'No changes were recorded from this document.'}</p>
            ) : (
              <div className="table-wrap"><table className="grid changes">
                <thead><tr><th>Clause</th><th>Before</th><th>After</th><th>Impact</th><th>Source</th><th>Check</th><th /></tr></thead>
                <tbody>{d.changes.map((c) => (
                  <tr key={c.key} data-item={`chg:${c.idx}`}>
                    <td className="small">{c.clause || '—'}</td>
                    <td><span className="struck">{c.before ?? <span className="muted">(new)</span>}</span></td>
                    <td className="strong-text">{c.after}</td>
                    <td><Chip tone="neutral">{humanize(c.impact)}</Chip></td>
                    <td><SourceButton refs={stepRefs(c)} compact /></td>
                    <td><ConfidenceMark confidence={c.confidence} compact /></td>
                    <td>{subjects.find((s) => s.id === c.subject)?.steps.length > 1 && (
                      <a className="small" href={sectionHref('amendments', c.subject)}>History</a>)}</td>
                  </tr>
                ))}</tbody>
              </table></div>
            )}
          </div>
        </section>
      ))}
    </div>
  )
}

export default function Amendments() {
  const { view, focus, printAll, sectionHref } = useAnalysis()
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
  const multi = am.subjects.filter((s) => s.steps.length > 1).length
  const rowHref = (s) => sectionHref(s.rowKind === 'tq' ? 'technical' : view.eligibility.rows.find((r) => r.id === s.rowId)?.stage === 'bid' ? 'eligibility' : 'conditions', s.rowId)

  return (
    <div className="section">
      <SectionHead icon="history" title="Corrigenda & addenda"
        subtitle="What the tender originally said, what each amendment changed, and what applies now. Old values are struck through; the current value is highlighted." />
      {am.docs.length === 0 && am.changes.length === 0 ? (
        <Empty>No amendments: no corrigendum, addendum or pre-bid reply was part of this analysis.</Empty>
      ) : (
        <>
          <div className="glance-row">
            <div className="glance"><span className="glance-num">{am.docs.length}</span><span>amendment documents</span></div>
            <div className="glance"><span className="glance-num">{am.changes.length}</span><span>changes recorded</span></div>
            <div className="glance"><span className="glance-num">{am.subjects.length}</span><span>items changed</span></div>
            <div className="glance"><span className="glance-num">{multi}</span><span>changed in more than one document</span></div>
          </div>
          <ol className="doc-strip" aria-label="Order of documents">
            <li className="doc-step base"><span className="doc-badge role-rfp">RFP</span><span><strong>Base tender</strong><small>{view.documents.base.map(shortFile).join(', ') || 'Base RFP'}</small></span></li>
            {am.docs.map((d) => (
              <li key={d.n} className="doc-step"><span className={`doc-badge role-${d.role}`}>A{d.n}</span>
                <span><strong title={d.file}>{shortFile(d.file || 'Unattributed')}</strong><small>{d.roleLabel} · {d.changes.length} {d.changes.length === 1 ? 'change' : 'changes'}{d.published ? ` · ${d.published}` : ''}</small></span></li>
            ))}
          </ol>
          {am.orderBasis.length > 0 && <p className="small muted order-basis"><Icon name="info" size={13} />Order of documents: {am.orderBasis.join('; ')}.</p>}
          {!printAll && (
            <div className="toolbar">
              <Segmented label="View" value={tab} onChange={setTab}
                options={[{ key: 'history', label: 'History by item', count: am.subjects.length }, { key: 'documents', label: 'By document', count: am.docs.length }]} />
              {tab === 'history' && (
                <Segmented label="Kind" value={impact} onChange={setImpact}
                  options={[{ key: 'all', label: 'All' }, ...['date', 'eligibility', 'technical', 'text'].filter((k) => kinds[k]).map((k) => ({ key: k, label: KIND_LABEL[k], count: kinds[k] }))]} />
              )}
            </div>
          )}
          {(printAll || tab === 'history') && (
            <div className="subjects">
              {subjects.map((s) => <Subject key={s.id} s={s} docs={am.docs} focused={focus === s.id} rowHref={rowHref} />)}
              {!subjects.length && <Empty>No changes of this kind.</Empty>}
            </div>
          )}
          {(printAll || tab === 'documents') && <ByDocument docs={am.docs} subjects={am.subjects} />}
          {(am.chains.submission.length > 0 || am.chains.opening.length > 0) && (
            <Panel title="Key dates as printed in each document" className="compact">
              {['submission', 'opening'].map((k) => am.chains[k].length > 0 && (
                <div key={k} className="chain">
                  <span className="label">{k === 'submission' ? 'Submission deadline' : 'Bid opening'}</span>
                  <ol>{am.chains[k].map((c, i) => <li key={i}><span className="num">{c.date}</span><small>{c.source}</small></li>)}</ol>
                </div>
              ))}
            </Panel>
          )}
          {am.dropped.length > 0 && (
            <Disclosure summary={`Entries set aside by validation (${am.dropped.length}) — restatements, “no change” replies and similar`}>
              <Value v={am.dropped} />
            </Disclosure>
          )}
        </>
      )}
    </div>
  )
}
