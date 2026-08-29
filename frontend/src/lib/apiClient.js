/**
 * Fetch wrapper for the RaQeeb API (AD-9.1: JWT access token in memory only,
 * refresh token in an httpOnly cookie the browser sends automatically).
 *
 * Access token is deliberately NOT persisted to localStorage/sessionStorage
 * - it lives only in this module's memory, so an XSS payload that can run
 * JS can still steal it (nothing defeats that), but it can't read it out of
 * storage after the fact, and it's gone on tab close/refresh (silent-refresh
 * on load re-obtains it from the refresh cookie instead).
 */

const API_BASE = '/api/v1'

let accessToken = null
let onAuthFailure = null

export function setAccessToken(token) {
  accessToken = token
}

export function getAccessToken() {
  return accessToken
}

export function registerAuthFailureHandler(handler) {
  onAuthFailure = handler
}

async function rawFetch(path, options) {
  const headers = new Headers(options.headers || {})
  if (accessToken) {
    headers.set('Authorization', 'Bearer ' + accessToken)
  }
  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  return fetch(API_BASE + path, {
    ...options,
    headers,
    credentials: 'include', // send the httpOnly refresh cookie
  })
}

// De-duplicate concurrent refresh attempts: two calls racing on a 401
// (e.g. two components fetching on mount, two tabs, React StrictMode's
// deliberate double-invoke of effects in dev) would otherwise both POST
// /auth/refresh with the same cookie - the second one then presents an
// already-rotated token, which the backend's reuse-detection can only tell
// apart from actual theft via a short grace window (see security.py). This
// keeps the client itself from creating that race in the first place: a
// refresh already in flight is awaited and reused instead of duplicated.
let refreshInFlight = null

async function tryRefresh() {
  if (refreshInFlight) {
    return refreshInFlight
  }
  refreshInFlight = (async () => {
    const res = await fetch(API_BASE + '/auth/refresh', {
      method: 'POST',
      credentials: 'include',
    })
    if (!res.ok) {
      return false
    }
    const body = await res.json()
    setAccessToken(body.access_token)
    return true
  })()
  try {
    return await refreshInFlight
  } finally {
    refreshInFlight = null
  }
}

/**
 * apiFetch(path, options) - like fetch(), but:
 *  - attaches the Bearer access token automatically
 *  - on a 401, attempts exactly ONE silent refresh + retry (covers the
 *    access token expiring mid-session); a second 401 after that means the
 *    refresh token itself is dead, so it calls onAuthFailure() and throws.
 */
export async function apiFetch(path, options = {}) {
  let res = await rawFetch(path, options)

  if (res.status === 401) {
    const refreshed = await tryRefresh()
    if (refreshed) {
      res = await rawFetch(path, options)
    }
  }

  if (res.status === 401) {
    if (onAuthFailure) {
      onAuthFailure()
    }
    throw new Error('Not authenticated')
  }

  return res
}

export async function apiJson(path, options = {}) {
  const res = await apiFetch(path, options)
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail || detail
    } catch (e) {
      // response wasn't JSON - keep statusText
    }
    const err = new Error(detail)
    err.status = res.status
    throw err
  }
  if (res.status === 204) {
    return null
  }
  return res.json()
}

export async function login(username, password) {
  const res = await fetch(API_BASE + '/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) {
    const err = new Error('Invalid username or password')
    err.status = res.status
    throw err
  }
  const body = await res.json()
  setAccessToken(body.access_token)
  return body
}

export async function logout() {
  try {
    await apiFetch('/auth/logout', { method: 'POST' })
  } finally {
    setAccessToken(null)
  }
}

export async function fetchMe() {
  return apiJson('/auth/me')
}
