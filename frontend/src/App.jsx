import { useEffect, useState } from 'react'
import './App.css'
import Home from './Home.jsx'
import JobPage from './JobPage.jsx'
import LegacyReports from './LegacyReports.jsx'
import { useRoute } from './lib/router.js'

function App() {
  const route = useRoute()
  const [config, setConfig] = useState(null)
  const [legacy, setLegacy] = useState(false)
  useEffect(() => {
    fetch('/api/config').then((r) => r.json()).then(setConfig).catch(() => setConfig(null))
  }, [])

  if (legacy) return <div className="legacy-root"><LegacyReports onBack={() => setLegacy(false)} /></div>

  const [first, jobId, section] = route.parts
  if (first === 'jobs' && jobId) {
    const printAll = section === 'print'
    return (
      <JobPage
        key={jobId}
        jobId={jobId}
        section={printAll ? 'overview' : section || 'overview'}
        focus={route.query.focus || null}
        printAll={printAll}
      />
    )
  }

  const homeView = first === 'discarded' ? 'discarded' : first === 'new' ? 'new' : 'pipeline'
  return <Home view={homeView} stageQuery={route.query.stage || 'all'} config={config} onLegacy={() => setLegacy(true)} />
}

export default App
