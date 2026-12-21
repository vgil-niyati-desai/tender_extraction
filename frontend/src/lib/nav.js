// Shared left-rail navigation: strictly overall pipeline & tender list (never per-tender sections).
import { shortTitle } from './adapter.js'
import { effectiveStage } from './desk.js'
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
        const authority = j.authority ? shortTitle(j.authority, 44) : ''
        const sub = isDiscarded
          ? ['No-bid', authority].filter(Boolean).join(' · ')
          : j.status === 'failed'
            ? 'Processing failed'
            : j.deadline ? `Due ${String(j.deadline).replace(/,.*$/, '')}` : authority
        return {
          key: `job:${j.job_id}`,
          label: shortTitle(rawTitle, 70),
          sub,
          title: `${rawTitle}${j.authority ? ` — ${j.authority}` : ''}`,
          href: href(['jobs', j.job_id]),
          active: activeJobId === j.job_id,
          dim: isDiscarded && activeJobId !== j.job_id,
          compact: true,
        }
      }),
    })
  }

  return groups
}
