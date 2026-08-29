/**
 * Real routing + auth wiring (was: placeholder shell with unguarded links).
 * docs/rbac_matrix.md: four FIXED role tiers (AD-1.1), each dashboard route
 * is wrapped in <ProtectedRoute> - a role that isn't allowed on a route is
 * redirected to /forbidden, not merely kept off a nav link.
 */
import { BrowserRouter, Routes, Route, Navigate, Link } from 'react-router-dom'

import { AuthProvider, useAuth } from './lib/authContext.js'
import { ProtectedRoute } from './lib/ProtectedRoute.js'
import LoginPage from './pages/LoginPage.jsx'
import ForbiddenPage from './pages/ForbiddenPage.jsx'
import TrafficOfficerDashboard from './pages/TrafficOfficerDashboard.jsx'
import SecurityOfficerDashboard from './pages/SecurityOfficerDashboard.jsx'
import ManagerDashboard from './pages/ManagerDashboard.jsx'
import SuperAdminDashboard from './pages/SuperAdminDashboard.jsx'

const NAV_ITEMS = [
  { to: '/traffic-officer', label: 'شرطي المرور', role: 'traffic_officer' },
  { to: '/security-officer', label: 'ضابط الأمن', role: 'security_officer' },
  { to: '/manager', label: 'المدير', role: 'manager' },
  { to: '/super-admin', label: 'المدير الأعلى', role: 'super_admin' },
]

function Shell({ children }) {
  const { user, logout } = useAuth()

  return (
    <div style={{ fontFamily: 'Segoe UI, Tahoma, sans-serif', padding: 24 }}>
      <nav style={{ display: 'flex', gap: 16, marginBottom: 24, alignItems: 'center' }}>
        {/* only the current role's own item is shown - a UX convenience,
            NOT the access control (that's ProtectedRoute, enforced whether
            or not this link is visible) */}
        {NAV_ITEMS.filter((item) => !user || item.role === user.role).map((item) => (
          <Link key={item.to} to={item.to}>
            {item.label}
          </Link>
        ))}
        {user && (
          <span style={{ marginInlineStart: 'auto', fontSize: 13, color: '#555' }}>
            {user.username} ({user.role}) — <button onClick={() => logout()}>خروج</button>
          </span>
        )}
      </nav>
      {children}
    </div>
  )
}

function RoleHome() {
  // Same real bug ProtectedRoute already guards against, found by live
  // testing: on first render `user` is null and the silent-refresh attempt
  // (AuthProvider's mount effect) hasn't resolved yet - redirecting to
  // /login on that alone fires BEFORE a valid session is even given a
  // chance to restore itself, stranding an already-logged-in user on the
  // login page (which has no "already authenticated" escape hatch of its
  // own). Must wait out 'loading' exactly like ProtectedRoute does.
  const { user, status } = useAuth()
  if (status === 'loading') return <p>جارٍ التحقق...</p>
  if (!user) return <Navigate to="/login" replace />
  const target = { traffic_officer: '/traffic-officer', security_officer: '/security-officer', manager: '/manager', super_admin: '/super-admin' }[user.role]
  return <Navigate to={target || '/login'} replace />
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Shell>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/forbidden" element={<ForbiddenPage />} />
            <Route path="/" element={<RoleHome />} />
            <Route
              path="/traffic-officer"
              element={
                <ProtectedRoute allowedRoles={['traffic_officer']}>
                  <TrafficOfficerDashboard />
                </ProtectedRoute>
              }
            />
            <Route
              path="/security-officer"
              element={
                <ProtectedRoute allowedRoles={['security_officer']}>
                  <SecurityOfficerDashboard />
                </ProtectedRoute>
              }
            />
            <Route
              path="/manager"
              element={
                <ProtectedRoute allowedRoles={['manager']}>
                  <ManagerDashboard />
                </ProtectedRoute>
              }
            />
            <Route
              path="/super-admin"
              element={
                <ProtectedRoute allowedRoles={['super_admin']}>
                  <SuperAdminDashboard />
                </ProtectedRoute>
              }
            />
            <Route path="*" element={<p>404</p>} />
          </Routes>
        </Shell>
      </AuthProvider>
    </BrowserRouter>
  )
}
