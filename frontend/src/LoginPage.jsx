import { useState } from 'react'
import { signIn } from './lib/auth.js'
import './styles/auth.css'

export default function LoginPage({ onSignedIn, notice = '' }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const submit = async (e) => {
    e.preventDefault()
    if (!username.trim() || !password) { setError('Enter your username and password.'); return }
    setBusy(true)
    setError('')
    try {
      onSignedIn(await signIn(username.trim(), password))
    } catch (err) {
      setError(err.message)
      setPassword('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="login-page">
      <form className="login-card" onSubmit={submit} noValidate>
        <div className="login-brand">
          <span className="login-mark" aria-hidden="true">TD</span>
          <div>
            <div className="login-org">VGIL bids</div>
            <h1 className="login-title">Tender Desk</h1>
          </div>
        </div>
        <p className="login-lead">Sign in to see the tender pipeline, eligibility checks and bid decisions.</p>

        <label className="login-field">
          <span>Username</span>
          <input type="text" name="username" autoComplete="username" autoCapitalize="none" spellCheck="false"
            value={username} onChange={(e) => setUsername(e.target.value)} autoFocus disabled={busy} />
        </label>
        <label className="login-field">
          <span>Password</span>
          <input type="password" name="password" autoComplete="current-password"
            value={password} onChange={(e) => setPassword(e.target.value)} disabled={busy} />
        </label>

        {(error || notice) && <p className="banner bad login-error" role="alert">{error || notice}</p>}

        <button className="btn primary login-submit" type="submit" disabled={busy}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
        <p className="login-foot">Accounts are set up by the Tender Desk administrator.</p>
      </form>
    </main>
  )
}
