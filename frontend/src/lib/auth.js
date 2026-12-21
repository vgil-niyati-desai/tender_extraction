// Sign-in state for the app. The session itself is an HttpOnly cookie the page never sees; what the page keeps is
// the signed-in user and the session's CSRF token, which every state-changing /api request must send back.
import { createContext, useContext } from 'react'

const SAFE = new Set(['GET', 'HEAD', 'OPTIONS'])
const listeners = new Set()
let state = { user: null, csrf: null }

export const AuthContext = createContext(null)
export const useUser = () => useContext(AuthContext)

/** The signed-in username (null when signed out). Used for "Recorded as". */
export const currentUsername = () => state.user?.username || null

function setSession(me) {
  state = me ? { user: { username: me.username, role: me.role }, csrf: me.csrf_token } : { user: null, csrf: null }
}

export function onSignedOut(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

function isApi(url) {
  try {
    const u = new URL(url, window.location.href)
    return u.origin === window.location.origin && u.pathname.startsWith('/api/')
  } catch {
    return false
  }
}

/**
 * Wrap window.fetch once: same-origin /api calls carry the CSRF header on POST/PUT/PATCH/DELETE, and a 401 from
 * any of them (the session ended) sends the app back to the sign-in page.
 */
export function installFetchGuard() {
  if (window.__tenderDeskFetchGuard) return
  window.__tenderDeskFetchGuard = true
  const original = window.fetch.bind(window)
  window.fetch = async (input, init = {}) => {
    const url = typeof input === 'string' || input instanceof URL ? String(input) : input.url
    const method = String(init.method || (typeof input === 'object' && input.method) || 'GET').toUpperCase()
    const api = isApi(url)
    let options = init
    if (api && !SAFE.has(method) && state.csrf) {
      const headers = new Headers(init.headers || (input instanceof Request ? input.headers : undefined))
      headers.set('X-CSRF-Token', state.csrf)
      options = { ...init, headers }
    }
    const response = await original(input, { credentials: 'same-origin', ...options })
    if (api && response.status === 401 && !url.includes('/api/auth/login') && state.user) {
      setSession(null)
      listeners.forEach((fn) => fn())
    }
    return response
  }
}

async function detail(response, fallback) {
  const body = await response.json().catch(() => ({}))
  return typeof body.detail === 'string' ? body.detail : fallback
}

/** The signed-in user, or null. */
export async function fetchMe() {
  const r = await fetch('/api/auth/me')
  if (r.status === 401) { setSession(null); return null }
  if (!r.ok) throw new Error(`The server answered ${r.status}.`)
  const me = await r.json()
  setSession(me)
  return state.user
}

export async function signIn(username, password) {
  const r = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!r.ok) throw new Error(await detail(r, r.status === 429 ? 'Too many attempts. Wait a few minutes.' : 'Sign-in failed.'))
  setSession(await r.json())
  return state.user
}

export async function signOut() {
  try {
    await fetch('/api/auth/logout', { method: 'POST' })
  } finally {
    setSession(null)
    listeners.forEach((fn) => fn())
  }
}
