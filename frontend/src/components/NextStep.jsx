import { Icon } from './ui.jsx'

/** Quiet "Next: …" link at the bottom of a tender tab, following the decision-flow tab order. */
export default function NextStep({ label, href, hint }) {
  if (!label || !href) return null
  return (
    <nav className="next-step" aria-label="Next section">
      {hint && <span className="next-step-hint">{hint}</span>}
      <a className="next-step-link" href={href}>
        <span>Next: {label}</span>
        <Icon name="arrow" size={15} />
      </a>
    </nav>
  )
}
