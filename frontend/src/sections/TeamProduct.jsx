// "Team & product": key staff and CVs (DECISIONS 29: every staff kind is closed, so a person decides every row), and the slot for product features.
import { useState } from 'react'
import { Card, Chip, Empty, Icon, Lead, useAnalysis } from '../components/ui.jsx'
import { EvidenceDetail, EvidenceSummary, EvidenceTag, ReadWarnings } from './EvidenceCheck.jsx'
import { useEvidence } from '../lib/evidence.js'
import { STAGE_LABEL, normaliseStaff } from '../lib/staff.js'

function StaffRow({ row, ev, focused = false }) {
  const [open, setOpen] = useState(focused)  // ?focus=ST-1 opens it, as on the other tabs
  // judged rows (to qualify, or earning marks) are shown like bid-stage eligibility rows; the others were never checked
  const asRow = { id: row.id, stage: row.judged ? 'bid' : row.stage }
  return (
    <li className={`staff-row ${open ? 'open' : ''}`} data-item={`st:${row.id}`}>
      <button type="button" className="staff-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="staff-code">{row.id}</span>
        <span className="staff-main">
          <span className="staff-title">{row.title}{row.roles.length > 0 && row.roles[0] !== row.title && <span className="staff-roles"> · {row.roles.join(', ')}</span>}</span>
          <span className="staff-meta">
            <Chip tone={row.stage === 'bid' ? 'info' : 'muted'}>{STAGE_LABEL[row.stage] || row.stage || 'Stage not stated'}</Chip>
            {row.marks !== null && row.marks !== undefined && <span>{row.marks} marks</span>}
            {row.page && <span>{row.page}</span>}
            {row.judged ? <EvidenceTag ev={ev} row={asRow} /> : <span className="ev-tag tone-muted">Not checked</span>}
          </span>
        </span>
        <Icon name="chevron" size={16} className="rot" />
      </button>
      {open && (
        <div className="staff-detail">
          <div>
            <span className="field-label">What the tender asks</span>
            <p className="prose">{row.requirement}</p>
            {row.proof && <p className="staff-proof"><strong>Proof asked:</strong> {row.proof}</p>}
          </div>
          {row.judged
            ? <EvidenceDetail ev={ev} row={asRow} />
            : <div className="ev-detail ev-muted"><span className="field-label">Suggested from company documents</span><p>Not checked: only demands that decide the bid or earn marks are checked.</p></div>}
        </div>
      )}
    </li>
  )
}

/** Key staff: the demands and the suggestions for them. Pure: ``ev`` is what useEvidence gives (tests pass it in). */
export function StaffSection({ ev, printAll = false, focus = null }) {
  const demands = ev.data?.demands
  const judged = demands?.rows.filter((r) => r.judged).length || 0
  return (
    <>
      {!printAll && <ReadWarnings warnings={ev.data?.extractionWarnings} />}
      <h3 id="key-staff">Key staff and CVs</h3>
      {printAll ? <Empty>Open the tender in the app to see the key staff.</Empty> : !ev.data ? <Empty>Loading…</Empty> : !demands.read ? (
        <Empty>This tender was analysed before its staff demands were read. Analyse it again to see them.</Empty>
      ) : (
        <>
          {demands.warnings.length > 0 && (
            <div className="verify-note" role="status"><Icon name="flag" size={14} /> <strong>Not everything was read.</strong> A staff demand may be missing here: {demands.warnings.join('; ')}.</div>
          )}
          {judged > 0 && <EvidenceSummary ev={ev} />}
          {demands.rows.length === 0 ? (
            demands.complete
              ? <Empty>The tender asks nothing about the bidder&rsquo;s people.</Empty>
              : <Empty>No staff demand was read; the reading was not complete. Look in the tender or analyse it again.</Empty>
          ) : (
            <Card title="What the tender asks about people" count={demands.rows.length} sub={`${judged} decide the bid or earn marks and are checked against VGIL's documents; the others are listed for the team.`}>
              <ul className="staff-list">{demands.rows.map((r) => <StaffRow key={r.id} row={r} ev={ev} focused={focus === r.id} />)}</ul>
            </Card>
          )}
        </>
      )}
    </>
  )
}

export default function TeamProduct() {
  const { jobId, printAll, focus } = useAnalysis()
  const ev = useEvidence(jobId, { enabled: !printAll && Boolean(jobId), path: 'staff', normalise: normaliseStaff })
  return (
    <div className="section">
      <Lead>Who the tender asks the bidder to have, and what VGIL&rsquo;s documents show about them. A person decides every staff row: the app shows the people and papers it found.</Lead>
      <StaffSection ev={ev} printAll={printAll} focus={focus} />

      <h3 id="product-features">Product features</h3>
      <Card title="Product features" sub="Added in a later version, after their own check is finished.">
        <Empty>Not in this version yet. Until then, compare the tender&rsquo;s feature list with the product yourself.</Empty>
      </Card>
    </div>
  )
}
