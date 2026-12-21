// Shared left-rail navigation: strictly overall pipeline & tender list (never per-tender sections).
import { shortTitle } from './adapter.js'
import { effectiveStage, stageBadge } from './desk.js'
import { countdown, dateKey } from './format.js'
import { href } from './router.js'

export function buildAppNav(jobs, { activeView = null, activeJobId = null } = {}) {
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
          active: activeView === 'pipeline', badge: jobs === null ? null : active.length,
        },
        {
          key: 'discarded', label: 'Discarded', short: 'Discarded', icon: 'xCircle', href: '#/discarded',
          active: activeView === 'discarded', badge: jobs === null ? null : discarded.length,
          badgeTone: discarded.length > 0 ? 'bad' : 'muted',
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
        const badge = stageBadge(j.desk)
        const isDiscarded = effectiveStage(j.desk) === 'discarded'
        const rawTitle = j.title || j.files?.map((f) => f.name).join(', ') || 'Tender'
        return {
          key: `job:${j.job_id}`,
          label: shortTitle(rawTitle, 38),
          title: `${rawTitle}${j.authority ? ` — ${j.authority}` : ''}`,
          href: href(['jobs', j.job_id]),
          active: activeJobId === j.job_id,
          dim: isDiscarded && activeJobId !== j.job_id,
          dot: j.status === 'incomplete' || j.status === 'failed' ? 'bad' : isDiscarded ? 'bad' : badge.tone === 'ok' ? 'ok' : null,
          compact: true,
        }
      }),
    })
  }

  return groups
}
