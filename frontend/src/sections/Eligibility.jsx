import { useMemo, useState } from 'react'
import { CATEGORY_GROUPS, humanize, STAGES } from '../lib/format.js'
import { placePoints } from '../lib/bid.js'
import { Empty, Icon, Lead, Segmented, useAnalysis } from '../components/ui.jsx'
import { CriteriaTable, rowLine } from './Criteria.jsx'
import { EvidenceSummary, ReadWarnings } from './EvidenceCheck.jsx'
import { useEvidence } from '../lib/evidence.js'

export default function Eligibility() {
  const { view, desk, readiness, deskActions, focus, printAll, display, jobId } = useAnalysis()
  // Suggestions from company documents (never part of the team's marking or the counts above)
  const ev = useEvidence(jobId, { enabled: !printAll && Boolean(jobId) && (view.eligibility.stageCounts.bid || 0) > 0 })
  const { rows, stageCounts } = view.eligibility
  const focusRow = rows.find((r) => r.id === focus)
  const [stage, setStage] = useState(() => (focusRow ? focusRow.stage : stageCounts.bid ? 'bid' : 'all'))
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('all')
  const [flags, setFlags] = useState({ review: false, amended: false, blockers: false, unchecked: false, points: false, showInactive: true })
  const points = useMemo(() => placePoints(view), [view])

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
      if (q && !r.search.includes(q)) {
        const l = rowLine(display, r)
        if (!`${l.headline} ${l.value} ${l.summary}`.toLowerCase().includes(q)) return false
      }
      if (category !== 'all' && r.group !== category) return false
      if (flags.review && r.confidence.status !== 'review') return false
      if (flags.amended && !r.subject && !r.amendedBy) return false
      if (flags.points && !points.byRow[r.id]?.length) return false
      const st = criteria[r.id]?.status || 'not_checked'
      if (flags.blockers && st !== 'not_met' && st !== 'need_doc') return false
      if (flags.unchecked && st !== 'not_checked') return false
      if (!flags.showInactive && r.inactive) return false
      return true
    })
  }, [staged, query, category, flags, desk, points, display])

  const stageOptions = [
    ...STAGES.map((s) => ({ key: s.key, label: s.short, count: stageCounts[s.key] || 0 })).filter((o) => o.count || o.key === 'bid'),
    ...Object.keys(stageCounts).filter((k) => !STAGES.some((s) => s.key === k) && stageCounts[k]).map((k) => ({ key: k, label: humanize(k), count: stageCounts[k] })),
    { key: 'all', label: 'All', count: rows.length },
  ]

  const reviewCount = staged.filter((r) => r.confidence.status === 'review').length
  const amendedCount = staged.filter((r) => r.subject || r.amendedBy).length
  const pointsCount = staged.filter((r) => points.byRow[r.id]?.length).length
  const uncheckedCount = staged.filter((r) => !desk?.criteria?.[r.id]?.status || desk.criteria[r.id].status === 'not_checked').length
  const el = readiness?.eligibility
  const bidTotal = rows.filter((r) => r.stage === 'bid' && !r.inactive).length
  const marked = el ? el.meets + el.notMet + el.needDoc : 0

  return (
    <div className="section">
      <Lead>
        What a bidder must meet to be considered for this tender, as amended. VGIL marks each one: meets, doesn't meet or needs a document.
      </Lead>

      {!printAll && <ReadWarnings warnings={ev.data?.extractionWarnings} />}

      {!printAll && el && bidTotal > 0 && (
        <div className="qualify-card">
          <div className="qualify-title">
            <span className="qualify-eyebrow">Can we qualify?</span>
            <span className="qualify-count"><strong>{marked}</strong> of {bidTotal} bid-stage requirements marked</span>
          </div>
          <div className="qualify-bar" aria-hidden="true">
            {el.meets > 0 && <span className="seg ok" style={{ flexGrow: el.meets }} />}
            {el.needDoc > 0 && <span className="seg warn" style={{ flexGrow: el.needDoc }} />}
            {el.notMet > 0 && <span className="seg bad" style={{ flexGrow: el.notMet }} />}
            {bidTotal - marked > 0 && <span className="seg none" style={{ flexGrow: bidTotal - marked }} />}
          </div>
          <ul className="qualify-stats">
            <li><span className="dot ok" />{el.meets} meet</li>
            <li><span className="dot bad" />{el.notMet} don&apos;t meet</li>
            <li><span className="dot warn" />{el.needDoc} need a document</li>
            <li><span className="dot none" />{bidTotal - marked} not marked</li>
          </ul>
        </div>
      )}

      {!printAll && ev.data && <EvidenceSummary ev={ev} />}

      {!rows.length ? (
        <Empty>No eligibility criteria were extracted from this tender.</Empty>
      ) : (
        <>
          {!printAll && (
            <div className="unified-toolbar elig-toolbar">
              <Segmented label="Requirement stage" options={stageOptions} value={stage} onChange={(v) => { setStage(v); setCategory('all') }} small />
              <div className="elig-toolbar-rest">
                <label className="search-box">
                  <Icon name="search" size={14} />
                  <input
                    type="search"
                    aria-label="Search requirements"
                    placeholder="Search requirements"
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
                    aria-pressed={flags.amended}
                    className={`pill-toggle ${flags.amended ? 'on' : ''}`}
                    onClick={() => setFlags((f) => ({ ...f, amended: !f.amended }))}
                  >
                    Amended <span className="seg-count">{amendedCount}</span>
                  </button>
                )}
                {pointsCount > 0 && (
                  <button
                    type="button"
                    aria-pressed={flags.points}
                    className={`pill-toggle ${flags.points ? 'on' : ''}`}
                    title="Requirements with an unclear clause or an item to read on the source page"
                    onClick={() => setFlags((f) => ({ ...f, points: !f.points }))}
                  >
                    Points to check <span className="seg-count">{pointsCount}</span>
                  </button>
                )}
                {deskActions ? (
                  <button
                    type="button"
                    aria-pressed={flags.unchecked}
                    className={`pill-toggle ${flags.unchecked ? 'on' : ''}`}
                    onClick={() => setFlags((f) => ({ ...f, unchecked: !f.unchecked }))}
                  >
                    Not marked <span className="seg-count">{uncheckedCount}</span>
                  </button>
                ) : reviewCount > 0 && (
                  <button
                    type="button"
                    aria-pressed={flags.review}
                    className={`pill-toggle ${flags.review ? 'on' : ''}`}
                    onClick={() => setFlags((f) => ({ ...f, review: !f.review }))}
                  >
                    To check <span className="seg-count">{reviewCount}</span>
                  </button>
                )}
              </div>
            </div>
          )}

          <CriteriaTable
            rows={filtered}
            showStage={stage === 'all'}
            points={points}
            evidence={printAll ? null : ev}
            emptyText="No requirements match these filters. Clear the search or pick All to see every requirement."
          />
        </>
      )}
    </div>
  )
}
