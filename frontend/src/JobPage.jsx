import { useEffect, useState } from 'react'
import Analysis from './Analysis.jsx'
import Shell from './Shell.jsx'
import { fetchDesk } from './lib/desk.js'
import { buildAppNav } from './lib/nav.js'
import { Card, Chip, Icon, Lead } from './components/ui.jsx'

const API = '/api'
const TERMINAL = ['complete', 'incomplete', 'failed']
const STAGES = [
  ['queued', 'Queued'],
  ['classifying', 'Sorting RFP and amendment files'],
  ['reading_pages', 'Reading pages (typed text first, scanned pages with two readers)'],
  ['extracting_rubric', 'Extracting requirements and scoring'],
  ['validating', 'Checking every row against the tender pages'],
  ['writing_report', 'Writing the report'],
]

function Progress({ job, jobsList, onResume }) {
  const idx = STAGES.findIndex(([k]) => k === job.stage)
  const failed = job.status === 'failed'
  const title = job.files.filter((f) => f.role === 'rfp' || f.label === 'rfp').map((f) => f.name).join(', ') || 'Tender'
  const groups = buildAppNav(jobsList, { activeJobId: job.job_id })
  return (
    <Shell groups={groups} eyebrow={failed ? 'Processing failed' : 'Reading the tender'} title={title}>
      <div className="section progress-wrap">
        <Lead>
          {failed
            ? 'Reading this tender stopped before the analysis was finished. The steps below show where it stopped.'
            : 'Tender Desk is reading the files below. The analysis opens here on its own when it is ready.'}
        </Lead>
        <Card title="Progress" sub={`Step ${Math.max(idx, 0) + 1} of ${STAGES.length}`} className="progress-card">
          <p className="progress-pages">
            <strong className="num">{job.pages_done} / {job.pages_total}</strong> pages read
            {job.pages_image_read > 0 && <span className="muted">· {job.pages_image_read} from page images</span>}
            {job.pages_failed > 0 && <span className="tone-text-warn">· {job.pages_failed} unreadable</span>}
          </p>
          {!TERMINAL.includes(job.status) && <div className="progress-track"><span className="progress-indicator" /></div>}
          <ol className="stage-list">
            {STAGES.map(([k, label], i) => (
              <li key={k} className={failed ? (i <= idx ? 'failed' : '') : i < idx ? 'done' : i === idx ? 'current' : ''}>
                <span className="stage-dot">{i < idx && !failed ? <Icon name="check" size={13} /> : i + 1}</span>{label}
              </li>
            ))}
          </ol>
          {failed && (
            <>
              <p className="banner bad" role="alert">{job.error || job.error_code || 'Processing failed.'}</p>
              <div><button type="button" className="btn primary" onClick={onResume}>Run again</button></div>
            </>
          )}
          {job.issues?.length > 0 && <ul className="plain small tone-text-warn">{job.issues.map((i) => <li key={i}>{i}</li>)}</ul>}
        </Card>
        <Card title="Files" count={job.files.length} sub="How each uploaded file was sorted">
          <ul className="file-rows">
            {job.files.map((f) => (
              <li key={f.name}>
                <span className="file-name">
                  {f.name}
                  {f.duplicate_of && <span className="file-note">Duplicate of {f.duplicate_of}, not used</span>}
                </span>
                <Chip tone="muted">{f.role || f.label || 'unsorted'}</Chip>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </Shell>
  )
}

export default function JobPage({ jobId, jobsList = null, onJobsMutated, section, focus, printAll }) {
  const [job, setJob] = useState(null)
  const [rubric, setRubric] = useState(null)
  const [desk, setDesk] = useState(null)
  const [error, setError] = useState('')
  const [poll, setPoll] = useState(0)

  useEffect(() => {
    let active = true
    let timer
    setError('')
    const tick = async () => {
      try {
        const r = await fetch(`${API}/jobs/${jobId}`)
        if (!r.ok) throw new Error(r.status === 404 ? 'This tender job was not found.' : 'Could not load the tender.')
        const body = await r.json()
        if (!active) return
        setJob(body)
        if (TERMINAL.includes(body.status)) {
          const [v, listed, deskState] = await Promise.all([
            fetch(`${API}/jobs/${jobId}/rubric`),
            fetch(`${API}/jobs`).then((x) => (x.ok ? x.json() : [])).catch(() => []),
            fetchDesk(jobId).catch(() => null),
          ])
          if (v.ok && active) {
            const data = await v.json()
            const summary = listed.find((j) => j.job_id === jobId)
            setJob({ ...data.job, imported: Boolean(summary?.imported), label: summary?.label || '' })
            setRubric(data.rubric)
            setDesk(deskState)
          }
          return
        }
        timer = window.setTimeout(tick, 2000)
      } catch (e) {
        if (active) setError(e.message)
      }
    }
    tick()
    return () => { active = false; window.clearTimeout(timer) }
  }, [jobId, poll])

  const resume = async () => {
    const r = await fetch(`${API}/jobs/${jobId}/resume`, { method: 'POST' })
    if (r.ok) { setRubric(null); setJob(await r.json()); setPoll((p) => p + 1) }
  }

  const handleDeskChange = (next) => {
    setDesk(next)
    onJobsMutated?.()
  }

  const navGroups = buildAppNav(jobsList, { activeJobId: jobId })
  if (error) {
    return (
      <Shell groups={navGroups} eyebrow="Tender" title="Unable to open tender">
        <div className="banner bad"><Icon name="alert" size={16} /><span>{error}</span></div>
      </Shell>
    )
  }
  if (!job) {
    return (
      <Shell groups={navGroups} eyebrow="Tender" title="Loading…">
        <div className="card"><div className="card-body"><p className="muted">Loading tender analysis…</p></div></div>
      </Shell>
    )
  }
  if (!rubric) return <Progress job={job} jobsList={jobsList} onResume={resume} />

  return (
    <Analysis
      jobId={jobId}
      job={job}
      jobsList={jobsList}
      rubric={rubric}
      desk={desk}
      onDeskChange={handleDeskChange}
      onResume={job.status === 'incomplete' && !job.imported ? resume : null}
      section={section}
      focus={focus}
      printAll={printAll}
    />
  )
}
