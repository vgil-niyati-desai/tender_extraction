import { Fragment, useEffect, useState } from 'react'
import LoginPage from './LoginPage.jsx'
import { AuthContext, fetchMe, installFetchGuard, onSignedOut } from './lib/auth.js'

installFetchGuard()

/** Shows the sign-in page until there is a session, then the app. A session that ends mid-use returns here. */
export default function AuthGate({ children }) {
  const [user, setUser] = useState(undefined) // undefined = checking
  const [problem, setProblem] = useState('')

  useEffect(() => {
    let live = true
    fetchMe()
      .then((u) => { if (live) setUser(u) })
      .catch((e) => { if (live) { setProblem(e.message); setUser(null) } })
    const off = onSignedOut(() => setUser(null))
    return () => { live = false; off() }
  }, [])

  if (user === undefined) return <div className="auth-wait" aria-busy="true" />
  if (!user) return <LoginPage notice={problem} onSignedIn={(u) => { setProblem(''); setUser(u) }} />
  // keyed by user so a different sign-in starts with fresh app state
  return <AuthContext.Provider value={user}><Fragment key={user.username}>{children}</Fragment></AuthContext.Provider>
}
