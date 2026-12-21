import { useEffect, useState } from 'react'

export function parseHash(hash) {
  const h = String(hash || '').replace(/^#/, '') || '/'
  const [path, query = ''] = h.split('?')
  return { parts: path.split('/').filter(Boolean).map(decodeURIComponent), query: Object.fromEntries(new URLSearchParams(query)) }
}

export function href(parts, query) {
  const q = query && Object.keys(query).length ? `?${new URLSearchParams(query)}` : ''
  return `#/${parts.map(encodeURIComponent).join('/')}${q}`
}

export function go(parts, query) {
  window.location.hash = href(parts, query)
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseHash(typeof window === 'undefined' ? '' : window.location.hash))
  useEffect(() => {
    const on = () => setRoute(parseHash(window.location.hash))
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return route
}
