import { useState } from 'react'
import { signOut, useUser } from '../lib/auth.js'
import { Icon } from './ui.jsx'
import '../styles/auth.css'

const ROLE_LABEL = { admin: 'Administrator' }

/** The signed-in user and Sign out, at the foot of the rail. */
export default function UserBadge() {
  const user = useUser()
  const [busy, setBusy] = useState(false)
  if (!user) return null
  return (
    <div className="rail-user">
      <span className="rail-user-icon" aria-hidden="true"><Icon name="user" size={15} /></span>
      <div className="rail-user-text">
        <div className="rail-user-name" title={user.username}>{user.username}</div>
        <div className="rail-user-role">{ROLE_LABEL[user.role] || user.role}</div>
      </div>
      <button type="button" className="btn ghost small" disabled={busy} title="Sign out of Tender Desk"
        onClick={() => { setBusy(true); signOut() }}>
        Sign out
      </button>
    </div>
  )
}
