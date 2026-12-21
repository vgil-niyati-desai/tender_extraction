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
  const printAll = first === 'jobs' && section === 'print'
  return (
    <div className={`app ${printAll ? 'is-print' : ''}`}>
      {!printAll && (
        <header className="topbar">
          <a className="brand" href="#/" aria-label="Tender analysis home">
            <span className="brand-mark">TA</span>
            <span>Tender Analysis</span>
          </a>
          {config?.extraction_model && <span className="topbar-meta small">Extraction: {config.extraction_model} on LLMThing</span>}
        </header>
      )}
      <div className="page">
        {first === 'jobs' && jobId
          ? <JobPage key={jobId} jobId={jobId} section={printAll ? 'overview' : section || 'overview'} focus={route.query.focus || null} printAll={printAll} />
          : <Home config={config} onLegacy={() => setLegacy(true)} />}
      </div>
    </div>
  )
}

export default App
