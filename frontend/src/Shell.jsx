import { useEffect, useState } from 'react'
import { Icon } from './components/ui.jsx'

const COLLAPSE_KEY = 'tender-desk-rail-collapsed'

function readCollapsed() {
  try { return window.localStorage.getItem(COLLAPSE_KEY) === '1' } catch { return false }
}

function RailItem({ item }) {
  return (
    <a href={item.href} className={`nav-item ${item.active ? 'active' : ''} ${item.dim ? 'is-dim' : ''}`} aria-current={item.active ? 'page' : undefined}
      title={item.title || item.label}>
      <Icon name={item.icon} size={17} />
      <span className="nav-label">{item.label}</span>
      <span className="nav-short" aria-hidden="true">{item.short || item.label}</span>
      {item.done && <Icon name="checkCircle" size={15} className="nav-done" />}
      {item.badge !== undefined && item.badge !== null && item.badge !== '' && <span className={`nav-badge tone-${item.badgeTone || 'muted'}`}>{item.badge}</span>}
      {item.dot && <span className={`nav-dot tone-${item.dot}`} />}
    </a>
  )
}

export default function Shell({ groups, openTender, eyebrow, title, headerRight, children }) {
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const [menu, setMenu] = useState(false)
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
      <aside className="rail" aria-label="Navigation">
        <div className="brand-block">
          <a className="brand-mark" href="#/" aria-label="Tender pipeline">TD</a>
          <div className="brand-text">
            <div className="brand-org">VGIL · Bids &amp; tenders</div>
            <div className="brand-title">Tender Desk</div>
          </div>
          <button type="button" className="rail-toggle" onClick={toggle} aria-label={collapsed ? 'Expand the menu' : 'Collapse the menu'} title={collapsed ? 'Expand the menu' : 'Collapse the menu'}>
            <Icon name={collapsed ? 'expand' : 'collapse'} size={15} />
          </button>
        </div>
        {openTender && (
          <div className="rail-kv">
            <div className="rail-kv-title">Open tender</div>
            {openTender.map(([k, v, tone]) => (
              <div key={k} className="rail-kv-row"><span>{k}</span><strong className={tone ? `tone-text-${tone}` : ''} title={String(v)}>{v}</strong></div>
            ))}
          </div>
        )}
        {groups.map((g) => (
          <div key={g.label} className="rail-group">
            <div className="rail-group-label">{g.label}</div>
            <nav className="rail-nav" aria-label={g.label}>
              {g.items.map((it) => <RailItem key={it.key} item={it} />)}
            </nav>
          </div>
        ))}
      </aside>
      {menu && <div className="rail-scrim" onClick={() => setMenu(false)} />}
      <div className="main">
        <header className="topbar">
          <button type="button" className="menu-btn" onClick={() => setMenu(!menu)} aria-label="Open the menu"><Icon name="menu" size={18} /></button>
          <div className="topbar-title">
            {eyebrow && <div className="eyebrow-line">{eyebrow}</div>}
            <h1 className="page-title">{title}</h1>
          </div>
          <div className="topbar-right">
            {headerRight}
          </div>
        </header>
        <div className="content">{children}</div>
      </div>
    </div>
  )
}
