/**
 * Auth context: holds the current user (from /auth/me) and exposes
 * login/logout. Written with React.createElement instead of JSX so this
 * file - the actual access-control logic - stays parseable by a plain JS
 * parser for real syntax verification (esprima) in an environment where
 * Node/a JSX transform isn't available; JSX is used only in the leaf
 * presentational page components.
 */
import { createContext, createElement, useCallback, useContext, useEffect, useRef, useState } from 'react'

import { fetchMe, login as apiLogin, logout as apiLogout, registerAuthFailureHandler } from './apiClient.js'

const AuthContext = createContext(null)

export function AuthProvider(props) {
  const [user, setUser] = useState(null)
  const [status, setStatus] = useState('loading') // 'loading' | 'authenticated' | 'anonymous'

  // Real bug found via live browser testing: the mount-time silent-refresh
  // below is async, and React 18 StrictMode (dev) deliberately double-
  // invokes effects - so TWO fetchMe() calls can be in flight from mount
  // alone. If the FIRST (soon-superseded) one resolves late - e.g. after
  // the user has since actually logged in - its callback would overwrite
  // the real, correct session with stale data, landing an authenticated
  // user back on /login or /forbidden. A generation counter fixes it
  // generally (not just the StrictMode case, but any mount-response-after-
  // login ordering): every auth-determining operation captures the CURRENT
  // generation and only applies its result if nothing newer has started.
  const generationRef = useRef(0)

  const clearUser = useCallback((gen) => {
    if (gen !== undefined && gen !== generationRef.current) return
    setUser(null)
    setStatus('anonymous')
  }, [])

  useEffect(() => {
    registerAuthFailureHandler(() => clearUser())
  }, [clearUser])

  useEffect(() => {
    // silent-refresh on load: the access token lives only in memory and is
    // gone after a page refresh, but the httpOnly refresh cookie survives -
    // fetchMe() triggers apiFetch's built-in 401 -> refresh -> retry path.
    const gen = generationRef.current
    fetchMe()
      .then((me) => {
        if (gen !== generationRef.current) return // superseded - ignore
        setUser(me)
        setStatus('authenticated')
      })
      .catch(() => {
        clearUser(gen)
      })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const login = useCallback(async (username, password) => {
    const gen = ++generationRef.current
    await apiLogin(username, password)
    const me = await fetchMe()
    if (gen === generationRef.current) {
      setUser(me)
      setStatus('authenticated')
    }
    return me
  }, [])

  const logout = useCallback(async () => {
    generationRef.current += 1
    await apiLogout()
    clearUser()
  }, [clearUser])

  const value = { user, status, login, logout }
  return createElement(AuthContext.Provider, { value }, props.children)
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (ctx === null) {
    throw new Error('useAuth() must be used inside <AuthProvider>')
  }
  return ctx
}
