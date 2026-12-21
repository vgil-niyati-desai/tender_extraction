import { useState } from 'react'
import { humanize, STAGES } from '../lib/format.js'
import { Empty, Panel, SectionHead, Segmented, useAnalysis, Value } from '../components/ui.jsx'
import { CriteriaTable } from './Criteria.jsx'

export default function Conditions() {
  const { view, focus, printAll } = useAnalysis()
  const { rows, stageCounts } = view.eligibility
  const stages = [...STAGES.filter((s) => s.key !== 'bid').map((s) => s.key),
    ...Object.keys(stageCounts).filter((k) => !STAGES.some((s) => s.key === k))]
  const present = stages.filter((k) => stageCounts[k])
  const focusRow = rows.find((r) => r.id === focus && r.stage !== 'bid')
  const [stage, setStage] = useState(focusRow ? focusRow.stage : present[0] || 'submission')
  const label = (k) => STAGES.find((s) => s.key === k)?.label || humanize(k)
  return (
    <div className="section">
      <SectionHead icon="list" title="Other conditions"
        subtitle="Documents and forms to submit, price-bid rules, evidence asked for later, and obligations after award, with the contract terms extracted from the tender." />
      {present.length === 0 ? <Empty>No submission, price-bid, later-stage or post-award requirements were extracted.</Empty> : printAll ? (
        present.map((k) => (
          <Panel key={k} title={label(k)} count={stageCounts[k]}>
            <CriteriaTable rows={rows.filter((r) => r.stage === k)} grouped={false} showStage={false} />
          </Panel>
        ))
      ) : (
        <>
          <Segmented label="Stage" value={stage} onChange={setStage}
            options={stages.map((k) => ({ key: k, label: label(k), count: stageCounts[k] || 0, disabled: !stageCounts[k] }))} />
          <CriteriaTable rows={rows.filter((r) => r.stage === stage)} grouped={stage === 'submission'} showStage={false} />
        </>
      )}
      <Panel title="Contract terms" count={view.contract.length || undefined}>
        {view.contract.length === 0 ? <Empty>No contract terms were extracted.</Empty> : (
          <div className="term-grid">
            {view.contract.map(([k, v]) => (
              <div key={k} className="term"><h4>{humanize(k)}</h4><Value v={v} /></div>
            ))}
          </div>
        )}
      </Panel>
      {view.overview.methodOther.length > 0 && (
        <Panel title="Other evaluation rules">
          <dl className="kv">{view.overview.methodOther.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd><Value v={v} /></dd></div>)}</dl>
        </Panel>
      )}
    </div>
  )
}
