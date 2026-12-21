import { useEffect, useState } from 'react'
import { Icon } from './components/ui.jsx'
import UserBadge from './components/UserBadge.jsx'

const COLLAPSE_KEY = 'tender-desk-rail-collapsed'

/** Saved choice wins; with no saved choice, `compactBelow` collapses the rail on narrow screens (tender pages). */
function readCollapsed(compactBelow) {
  let saved = null
  try { saved = window.localStorage.getItem(COLLAPSE_KEY) } catch { /* storage blocked */ }
  if (saved === '1' || saved === '0') return saved === '1'
  return Boolean(compactBelow) && typeof window !== 'undefined' && window.innerWidth < compactBelow
}

function RailItem({ item }) {
  return (
    <a
      href={item.href}
      className={`nav-item ${item.active ? 'active' : ''} ${item.dim ? 'is-dim' : ''} ${item.compact ? 'is-compact' : ''}`}
      aria-current={item.active ? 'page' : undefined}
      title={item.title || item.label}
    >
      {item.icon && <Icon name={item.icon} size={16} />}
      <span className="nav-label">{item.label}</span>
      {item.compact && item.hint && <span className={`nav-hint tone-text-${item.hintTone || 'muted'}`}>{item.hint}</span>}
      <span className="nav-short" aria-hidden="true">{item.short || item.label}</span>
      {item.badge !== undefined && item.badge !== null && item.badge !== '' && (
        <span className={`nav-badge tone-${item.badgeTone || 'muted'}`}>{item.badge}</span>
      )}
    </a>
  )
}

/**
 * `stackedHeader`: header actions share the eyebrow line and the title gets the full width below (tender pages,
 * where the full title runs to two lines).
 */
export default function Shell({ groups, eyebrow, title, titleTooltip, headerRight, subHeader, children, compactBelow = 0, stackedHeader = false }) {
  const [collapsed, setCollapsed] = useState(() => readCollapsed(compactBelow))
  const [menu, setMenu] = useState(false)
  // Tender pages show the full title at the top; once scrolled, the sticky header compacts it to one line.
  const [scrolled, setScrolled] = useState(false)
  useEffect(() => {
    if (!stackedHeader) return undefined
    // hysteresis so the height change of the compact header can't make it flip back and forth
    const on = () => setScrolled((was) => (was ? window.scrollY > 8 : window.scrollY > 96))
    on()
    window.addEventListener('scroll', on, { passive: true })
    return () => window.removeEventListener('scroll', on)
  }, [stackedHeader])
  useEffect(() => {
    const close = () => setMenu(false)
    window.addEventListener('hashchange', close)
    return () => window.removeEventListener('hashchange', close)
  }, [])
  const toggle = () => {
    const next = !collapsed
    setCollapsed(next)
    try { window.localStorage.setItem(COLLAPSE_KEY, next ? '1' : '0') } catch { /* not persisted */ }
  }
  return (
    <div className={`shell ${collapsed ? 'is-collapsed' : ''} ${menu ? 'menu-open' : ''}`}>
      <aside className="rail" aria-label="Tender navigation">
        <div className="brand-block">
          <a className="brand-mark" href="#/" aria-label="Tender pipeline">TD</a>
          <div className="brand-text">
            <div className="brand-org">VGIL bids</div>
            <div className="brand-title">Tender Desk</div>
          </div>
          <button
            type="button"
            className="rail-toggle"
            onClick={toggle}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            <Icon name={collapsed ? 'expand' : 'collapse'} size={15} />
          </button>
        </div>
        {groups.map((g) => (
          <div key={g.label} className={`rail-group ${g.hideWhenCollapsed ? 'hide-collapsed' : ''}`}>
            <div className="rail-group-label">{g.label}</div>
            <nav className="rail-nav" aria-label={g.label}>
              {g.items.map((it) => <RailItem key={it.key} item={it} />)}
            </nav>
          </div>
        ))}
        <UserBadge />
      </aside>
      {menu && <div className="rail-scrim" onClick={() => setMenu(false)} />}
      <div className="main">
        <div className={`sticky-chrome ${stackedHeader && scrolled ? 'is-scrolled' : ''}`}>
          <header className={`topbar ${stackedHeader ? 'is-stacked' : ''}`}>
            <button type="button" className="menu-btn" onClick={() => setMenu(!menu)} aria-label="Open menu">
              <Icon name="menu" size={18} />
            </button>
            <div className="topbar-title">
              {eyebrow && <div className="eyebrow-line">{eyebrow}</div>}
              <h1 className="page-title" title={titleTooltip || undefined}>{title}</h1>
            </div>
            <div className="topbar-right">
              {headerRight}
            </div>
          </header>
          {subHeader}
        </div>
        <div className="content">{children}</div>
      </div>
    </div>
  )
}
