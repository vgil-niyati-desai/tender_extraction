import { Card, Chip, Disclosure, Lead, useAnalysis } from '../components/ui.jsx'
import Review, { ReviewCheckNotes } from './Review.jsx'
import Reports, { ExtractionNotes } from './Reports.jsx'

/** Short codes (RFP, A1, N1 …) used in every source chip, mapped to the files they stand for. */
export function DocumentLegend() {
  const { view, openSource } = useAnalysis()
  const legend = view.docs.legend
  const am = view.amendments
  return (
    <Card title="Documents in this tender" count={legend.length} sub="The short codes used in source links on every screen">
      {legend.length === 0 ? (
        <p className="muted">No source documents listed.</p>
      ) : (
        <div className="table-wrap">
          <table className="grid doc-table">
            <thead>
              <tr><th>Code</th><th>File name</th><th>Type</th><th className="r">Changes</th></tr>
            </thead>
            <tbody>
              {legend.map((d) => {
                const amDoc = am.docs.find((x) => x.file === d.file)
                return (
                  <tr key={d.code + d.file}>
                    <td>
                      <button
                        type="button"
                        className={`doc-code role-${d.role}`}
                        title={`Open ${d.file} page 1`}
                        onClick={() => openSource({ file: d.file, page: 1, label: d.file })}
                      >
                        {d.code}
                      </button>
                    </td>
                    <td>
                      <span className="doc-file">{d.file}</span>
                      {d.published && <div className="doc-meta">Published {d.published}</div>}
                    </td>
                    <td><Chip tone="muted">{d.label}</Chip></td>
                    <td className="r num">{amDoc ? amDoc.changes.length : <span className="faint">—</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

export default function Documents() {
  return (
    <div className="section documents-tab">
      <Lead>The files that make up this tender, the points in them worth checking before VGIL bids, and the reports you can download.</Lead>
      <DocumentLegend />
      <Review embedded />
      <Reports embedded />
      <Card title="Technical notes" sub="How the analysis was produced and what the automatic checks noted. Not needed for the bid decision." className="tech-notes">
        <Disclosure summary="Show technical notes">
          <div className="tn-stack">
            <ReviewCheckNotes />
            <ExtractionNotes />
          </div>
        </Disclosure>
      </Card>
    </div>
  )
}
