import { useMemo, useState } from 'react'
import { CATEGORY_GROUPS, humanize, STAGES } from '../lib/format.js'
import { Chip, Empty, Icon, Panel, SectionHead, Segmented, useAnalysis } from '../components/ui.jsx'
import { CriteriaTable } from './Criteria.jsx'

function Filters({ rows, query, setQuery, flags, setFlags, groupsShown, setGroups }) {
  const counts = useMemo(() => {
    const c = {}
    for (const r of rows) c[r.group] = (c[r.group] || 0) + 1
    return c
  }, [rows])
  return (
    <div className="filters">
      <label className="search">
        <Icon name="search" size={15} />
        <input type="search" placeholder="Search requirement, clause, evidence…" value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      <div className="chip-filters">
        {CATEGORY_GROUPS.filter((g) => counts[g.key]).map((g) => (
          <button key={g.key} type="button" className={`filter-chip ${groupsShown.has(g.key) ? 'on' : ''}`}
            onClick={() => setGroups((s) => { const n = new Set(s); if (n.has(g.key)) n.delete(g.key); else n.add(g.key); return n })}>
            {g.label}<span>{counts[g.key]}</span>
          </button>
        ))}
      </div>
      <div className="toggles">
        <label><input type="checkbox" checked={flags.review} onChange={(e) => setFlags({ ...flags, review: e.target.checked })} /> Needs review</label>
        <label><input type="checkbox" checked={flags.amended} onChange={(e) => setFlags({ ...flags, amended: e.target.checked })} /> Amended</label>
        <label><input type="checkbox" checked={flags.inactive} onChange={(e) => setFlags({ ...flags, inactive: e.target.checked })} /> Show deleted / not applicable</label>
      </div>
    </div>
  )
}

export function useCriteriaFilter(rows) {
  const [query, setQuery] = useState('')
  const [flags, setFlags] = useState({ review: false, amended: false, inactive: true })
  const [groupsShown, setGroups] = useState(() => new Set())
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return rows.filter((r) => (!q || r.search.includes(q))
      && (!flags.review || r.confidence.status === 'review')
      && (!flags.amended || r.subject || r.amendedBy)
      && (flags.inactive || !r.inactive)
      && (!groupsShown.size || groupsShown.has(r.group)))
  }, [rows, query, flags, groupsShown])
  return { filtered, controls: { query, setQuery, flags, setFlags, groupsShown, setGroups } }
}

export default function Eligibility() {
  const { view, focus, printAll } = useAnalysis()
  const { rows, stageCounts } = view.eligibility
  const focusRow = rows.find((r) => r.id === focus)
  const [stage, setStage] = useState(() => (focusRow ? focusRow.stage : stageCounts.bid ? 'bid' : 'all'))
  const staged = printAll ? rows.filter((r) => r.stage === 'bid') : stage === 'all' ? rows : rows.filter((r) => r.stage === stage)
  const { filtered, controls } = useCriteriaFilter(staged)
  const bid = rows.filter((r) => r.stage === 'bid')
  const financial = bid.filter((r) => r.group === 'financial')
  const experience = bid.filter((r) => r.group === 'experience')
  const options = [
    ...STAGES.map((s) => ({ key: s.key, label: s.short, count: stageCounts[s.key] || 0 })).filter((o) => o.count || o.key === 'bid'),
    ...Object.keys(stageCounts).filter((k) => !STAGES.some((s) => s.key === k) && stageCounts[k]).map((k) => ({ key: k, label: humanize(k), count: stageCounts[k] })),
    { key: 'all', label: 'All stages', count: rows.length },
  ]
  return (
    <div className="section">
      <SectionHead icon="shield" title="Eligibility"
        subtitle="Every pre-qualification requirement with its threshold, the evidence to submit and where the tender states it. Bid-stage conditions decide whether a bid is considered; the other stages are listed under Other conditions." />
      {!rows.length ? <Empty>The rubric has no eligibility rows.</Empty> : (
        <>
          <div className="glance-row">
            <div className="glance"><span className="glance-num">{bid.length}</span><span>bid-stage conditions</span></div>
            <div className="glance"><span className="glance-num">{financial.length}</span><span>financial (turnover, net worth…)</span></div>
            <div className="glance"><span className="glance-num">{experience.length}</span><span>experience</span></div>
            <div className="glance"><span className="glance-num">{rows.filter((r) => r.subject || r.amendedBy).length}</span><span>changed by amendments</span></div>
            <div className="glance"><span className={`glance-num ${rows.some((r) => r.confidence.status === 'review') ? 'warn' : ''}`}>{rows.filter((r) => r.confidence.status === 'review').length}</span><span>need review</span></div>
          </div>
          {!printAll && <Segmented label="Stage" options={options} value={stage} onChange={setStage} />}
          {!printAll && <Filters rows={staged} {...controls} />}
          <CriteriaTable rows={filtered} showStage={stage === 'all'} emptyText="No requirements match these filters." />
          {financial.some((r) => r.ruleRaw) && (
            <Panel title="Financial thresholds at a glance" className="compact">
              <ul className="threshold-list">
                {financial.map((r) => (
                  <li key={r.id}><strong>{r.title}</strong><span className="num">{r.rule || r.figures.join(', ') || '—'}</span>
                    {r.subject && <Chip tone="amend" icon="history">amended</Chip>}</li>
                ))}
              </ul>
            </Panel>
          )}
        </>
      )}
    </div>
  )
}
