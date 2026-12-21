import Overview from './Overview.jsx'
import Dates from './Dates.jsx'

/** Overview tab: tender brief, bid stage, key details and evaluation, then all dates & fees. */
export default function OverviewTab() {
  return (
    <div className="section overview-tab">
      <Overview />
      <Dates embedded />
    </div>
  )
}
