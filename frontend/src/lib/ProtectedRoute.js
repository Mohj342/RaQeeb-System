/**
 * Route guard - the real enforcement point that keeps each role inside its
 * own scope (docs/rbac_matrix.md), not just navigation links that happen
 * not to point elsewhere. Every dashboard route is wrapped in this.
 *
 * React.createElement instead of JSX for the same real-syntax-verification
 * reason as authContext.js - this IS the security-relevant file.
 */
import { createElement } from 'react'
import { Navigate, useLocation } from 'react-router-dom'

import { useAuth } from './authContext.js'

export function ProtectedRoute(props) {
  const { allowedRoles, children } = props
  const { user, status } = useAuth()
  const location = useLocation()

  if (status === 'loading') {
    return createElement('p', null, 'جارٍ التحقق...')
  }

  if (status === 'anonymous' || user === null) {
    return createElement(Navigate, { to: '/login', replace: true, state: { from: location } })
  }

  if (Array.isArray(allowedRoles) && !allowedRoles.includes(user.role)) {
    return createElement(Navigate, { to: '/forbidden', replace: true })
  }

  return children
}
