/**
 * Route guard - the real enforcement point that keeps each role inside its
 * own scope (docs/rbac_matrix.md), not just navigation links that happen
 * not to point elsewhere. Every dashboard route is wrapped in this.
 *
 * React.createElement instead of JSX for the same real-syntax-verification
 * reason as authContext.js - this IS the security-relevant file.
 */
import { createElement } from 'react'
import { Navigate } from 'react-router-dom'

import { useAuth } from './authContext.js'

export function ProtectedRoute(props) {
  const { allowedRoles, children } = props
  const { user, status } = useAuth()

  if (status === 'loading') {
    return createElement('p', null, 'جارٍ التحقق...')
  }

  // NOTE: deliberately NOT passing state:{from: location} here - this app
  // has exactly one fixed home page per role, so there is no legitimate
  // "return to where you came from" destination to restore, and doing so
  // was the actual root cause of a real bug (see LoginPage.jsx) - stale
  // router history state from a PREVIOUS session's redirect surviving a
  // reload of the same /login URL and hijacking a later, different login.
  if (status === 'anonymous' || user === null) {
    return createElement(Navigate, { to: '/login', replace: true })
  }

  if (Array.isArray(allowedRoles) && !allowedRoles.includes(user.role)) {
    return createElement(Navigate, { to: '/forbidden', replace: true })
  }

  return children
}
