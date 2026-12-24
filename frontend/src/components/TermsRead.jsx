// Shared by "Commercial terms" and "Financial bid": what could not be read, said before anything else on the page.
import { gapsOf, pagesRead } from '../lib/commercial.js'
import { Empty, Icon } from './ui.jsx'

/** The page's content, or the reason there is none. */
export default function TermsRead({ data, error, children }) {
  if (!data) return <Empty>{error || 'Loading…'}</Empty>
  if (!data.read) return <Empty>This tender was analysed before contract and price terms were read. Analyse it again to see them.</Empty>
  const gaps = gapsOf(data.status)
  return (
    <>
      {error && <p className="verify-note" role="alert">{error}</p>}
      {gaps.length > 0 && (
        <div className="verify-note" role="status" data-gaps={gaps.length}>
          <Icon name="flag" size={14} /> <strong>Not everything was read.</strong> A term or price line may be missing here: {gaps.join('; ')}.
        </div>
      )}
      {children}
      {pagesRead(data.status) && <p className="muted small">{pagesRead(data.status)}.</p>}
    </>
  )
}
