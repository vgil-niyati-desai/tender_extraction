import { useMemo, useState } from 'react'
import { CATEGORY_GROUPS, humanize, STAGES } from '../lib/format.js'
import { Empty, Icon, Lead, Segmented, useAnalysis } from '../components/ui.jsx'
import { CriteriaTable } from './Criteria.jsx'

export default function Eligibility() {
  const { view, desk, focus, printAll } = useAnalysis()
  const { rows, stageCounts } = view.eligibility
  const focusRow = rows.find((r) => r.id === focus)
  const [stage, setStage] = useState(() => (focusRow ? focusRow.stage : stageCounts.bid ? 'bid' : 'all'))
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('all')
  const [flags, setFlags] = useState({ review: false, amended: false, blockers: false, unchecked: false, showInactive: true })

  const staged = printAll
    ? rows.filter((r) => r.stage === 'bid')
    : stage === 'all' ? rows : rows.filter((r) => r.stage === stage)

  const catCounts = useMemo(() => {
    const c = {}
    for (const r of staged) c[r.group] = (c[r.group] || 0) + 1
    return c
  }, [staged])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    const criteria = desk?.criteria || {}
    return staged.filter((r) => {
      if (q && !r.search.includes(q)) return false
      if (category !== 'all' && r.group !== category) return false
      if (flags.review && r.confidence.status !== 'review') return false
      if (flags.amended && !r.subject && !r.amendedBy) return false
      const st = criteria[r.id]?.status || 'not_checked'
      if (flags.blockers && st !== 'not_met' && st !== 'need_doc') return false
      if (flags.unchecked && st !== 'not_checked') return false
      if (!flags.showInactive && r.inactive) return false
      return true
    })
  }, [staged, query, category, flags, desk])

  const stageOptions = [
    ...STAGES.map((s) => ({ key: s.key, label: s.short, count: stageCounts[s.key] || 0 })).filter((o) => o.count || o.key === 'bid'),
    ...Object.keys(stageCounts).filter((k) => !STAGES.some((s) => s.key === k) && stageCounts[k]).map((k) => ({ key: k, label: humanize(k), count: stageCounts[k] })),
    { key: 'all', label: 'All stages', count: rows.length },
  ]

  const reviewCount = staged.filter((r) => r.confidence.status === 'review').length
  const amendedCount = staged.filter((r) => r.subject || r.amendedBy).length
  const blockerCount = staged.filter((r) => ['not_met', 'need_doc'].includes(desk?.criteria?.[r.id]?.status)).length

  return (
    <div className="section">
      <Lead>
        Can we qualify? Review every eligibility requirement with its current amended threshold, mark whether VGIL meets it, and click any source code to inspect the tender page.
      </Lead>

      {!rows.length ? (
        <Empty>No eligibility criteria were extracted from this tender.</Empty>
      ) : (
        <>
          {!printAll && (
            <div className="unified-toolbar">
              <Segmented label="Requirement stage" options={stageOptions} value={stage} onChange={(v) => { setStage(v); setCategory('all') }} small />
              <label className="search-box">
                <Icon name="search" size={14} />
                <input
                  type="search"
                  placeholder="Search requirement, threshold, evidence…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </label>
              <select
                className="select-box"
                aria-label="Filter by category"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                <option value="all">All categories ({staged.length})</option>
                {CATEGORY_GROUPS.filter((g) => catCounts[g.key]).map((g) => (
                  <option key={g.key} value={g.key}>{g.label} ({catCounts[g.key]})</option>
                ))}
              </select>
              {amendedCount > 0 && (
                <button
                  type="button"
                  className={`pill-toggle ${flags.amended ? 'on' : ''}`}
                  onClick={() => setFlags((f) => ({ ...f, amended: !f.amended }))}
                >
                  Amended <span className="seg-count">{amendedCount}</span>
                </button>
              )}
              {reviewCount > 0 && (
                <button
                  type="button"
                  className={`pill-toggle ${flags.review ? 'on' : ''}`}
                  onClick={() => setFlags((f) => ({ ...f, review: !f.review }))}
                >
                  To check <span className="seg-count">{reviewCount}</span>
                </button>
              )}
              {blockerCount > 0 && (
                <button
                  type="button"
                  className={`pill-toggle ${flags.blockers ? 'on' : ''}`}
                  onClick={() => setFlags((f) => ({ ...f, blockers: !f.blockers }))}
                >
                  Blockers <span className="seg-count">{blockerCount}</span>
                </button>
              )}
              <button
                type="button"
                className={`pill-toggle ${flags.unchecked ? 'on' : ''}`}
                onClick={() => setFlags((f) => ({ ...f, unchecked: !f.unchecked }))}
              >
                Unchecked
              </button>
            </div>
          )}

          <CriteriaTable
            rows={filtered}
            showStage={stage === 'all'}
            emptyText="No requirements match the current filters."
          />
        </>
      )}
    </div>
  )
}
