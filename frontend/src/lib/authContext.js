/**
 * Auth context: holds the current user (from /auth/me) and exposes
 * login/logout. Written with React.createElement instead of JSX so this
 * file - the actual access-control logic - stays parseable by a plain JS
 * parser for real syntax verification (esprima) in an environment where
 * Node/a JSX transform isn't available; JSX is used only in the leaf
 * presentational page components.
 */
import { createContext, createElement, useCallback, useContext, useEffect, useState } from 'react'

import { fetchMe, login as apiLogin, logout as apiLogout, registerAuthFailureHandler } from './apiClient.js'

const AuthContext = createContext(null)

export function AuthProvider(props) {
  const [user, setUser] = useState(null)
  const [status, setStatus] = useState('loading') // 'loading' | 'authenticated' | 'anonymous'

  const clearUser = useCallback(() => {
    setUser(null)
    setStatus('anonymous')
  }, [])

  useEffect(() => {
    registerAuthFailureHandler(clearUser)
  }, [clearUser])

  useEffect(() => {
    // silent-refresh on load: the access token lives only in memory and is
    // gone after a page refresh, but the httpOnly refresh cookie survives -
    // fetchMe() triggers apiFetch's built-in 401 -> refresh -> retry path.
    fetchMe()
      .then((me) => {
        setUser(me)
        setStatus('authenticated')
      })
      .catch(() => {
        clearUser()
      })
  }, [clearUser])

  const login = useCallback(async (username, password) => {
    await apiLogin(username, password)
    const me = await fetchMe()
    setUser(me)
    setStatus('authenticated')
    return me
  }, [])

  const logout = useCallback(async () => {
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
