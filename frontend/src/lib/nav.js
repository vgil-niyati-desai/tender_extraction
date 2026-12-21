// Shared left-rail navigation: strictly overall pipeline & tender list (never per-tender sections).
import { shortTitle } from './adapter.js'
import { deadlineState } from './bid.js'
import { effectiveStage } from './desk.js'
import { countdown, dateKey } from './format.js'
import { href } from './router.js'

/** Desk stages after which a passed deadline is expected (the bid went in), so the tender stays active. */
const AFTER_SUBMISSION = ['submitted', 'result']

/** Closed = the submission deadline has passed before VGIL submitted. Never changes the stored desk stage. */
export function isClosed(deadline, desk) {
  return Boolean(deadline?.closed) && !AFTER_SUBMISSION.includes(effectiveStage(desk))
}

/** Deadline state from the job summary's (final) deadline; Home refines it with the rubric's tender_meta. */
export const jobDeadline = (job) => deadlineState({ final_submission_date: job?.deadline })

// Short tender titles from LLMThing display text (tender.title_short), remembered by job id once Home has
// fetched them, so the tender list in the left rail can use them on every page. Absent → the full title.
const shortTitles = new Map()

/** Remember (or forget, with an empty title) a job's short title for the rail. */
export function rememberShortTitle(jobId, title) {
  if (!jobId) return
  const t = typeof title === 'string' ? title.trim() : ''
  if (t) shortTitles.set(jobId, t)
  else shortTitles.delete(jobId)
}

export function buildAppNav(jobs, { activeView = null, activeJobId = null, shortTitles: titles = shortTitles } = {}) {
  const list = Array.isArray(jobs) ? jobs : []
  const active = []
  const discarded = []
  for (const j of list) {
    if (effectiveStage(j.desk) === 'discarded') discarded.push(j)
    else active.push(j)
  }

  const sortKey = (j) => {
    const k = dateKey(String(j.deadline || ''))
    if (k === null) return 9e12
    const cd = countdown(j.deadline)
    return cd && cd.days < 0 ? 5e12 - cd.days : k
  }
  active.sort((a, b) => sortKey(a) - sortKey(b))

  const groups = [
    {
      label: 'Pipeline',
      items: [
        {
          key: 'pipeline', label: 'Active pipeline', short: 'Pipeline', icon: 'layers', href: '#/',
          active: activeView === 'pipeline', badge: jobs === null ? null : active.filter((j) => !isClosed(jobDeadline(j), j.desk)).length,
        },
        {
          key: 'discarded', label: 'Discarded', short: 'Discarded', icon: 'xCircle', href: '#/discarded',
          active: activeView === 'discarded', badge: jobs === null ? null : discarded.length,
          badgeTone: 'muted',
        },
        {
          key: 'new', label: 'Add / import tender', short: 'Add', icon: 'plus', href: '#/new',
          active: activeView === 'new',
        },
      ],
    },
  ]

  const ordered = [...active, ...discarded]
  if (ordered.length > 0) {
    groups.push({
      label: 'Tenders',
      hideWhenCollapsed: true,
      items: ordered.map((j) => {
        const isDiscarded = effectiveStage(j.desk) === 'discarded'
        const rawTitle = j.title || j.files?.map((f) => f.name).join(', ') || 'Tender'
        const cd = j.deadline ? countdown(j.deadline) : null
        // One small hint per tender: no-bid, failed, closed, or days to the deadline
        let hint = ''
        let hintTone = 'muted'
        if (isDiscarded) hint = 'No-bid'
        else if (j.status === 'failed') { hint = 'Failed'; hintTone = 'bad' }
        else if (cd && cd.days < 0) hint = 'Closed'
        else if (cd && cd.days === 0) { hint = 'Today'; hintTone = 'bad' }
        else if (cd) { hint = `${cd.days}d`; hintTone = cd.days <= 7 ? 'bad' : cd.days <= 14 ? 'warn' : 'muted' }
        const deadlineLine = j.deadline ? `Deadline: ${j.deadline}${cd ? ` (${cd.text})` : ''}` : 'Deadline not stated'
        return {
          key: `job:${j.job_id}`,
          label: titles.get(j.job_id) || shortTitle(rawTitle, 60),
          hint,
          hintTone,
          title: [rawTitle, j.authority, isDiscarded ? 'No-bid' : deadlineLine].filter(Boolean).join('\n'),
          href: href(['jobs', j.job_id]),
          active: activeJobId === j.job_id,
          dim: (isDiscarded || (cd && cd.days < 0)) && activeJobId !== j.job_id,
          compact: true,
        }
      }),
    })
  }

  return groups
}
