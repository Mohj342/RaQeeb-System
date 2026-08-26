/**
 * Routing shell only - one route per role (AD-1.1: four FIXED tiers).
 *
 * Scaffolding stage: these are placeholders, not real pages. What the four
 * roles are allowed to SEE is defined in docs/rbac_matrix.md; none of that is
 * enforced here yet - route guards come with the auth work.
 */
import { BrowserRouter, Routes, Route, Navigate, Link } from 'react-router-dom'

import TrafficOfficerDashboard from './pages/TrafficOfficerDashboard.jsx'
import SecurityOfficerDashboard from './pages/SecurityOfficerDashboard.jsx'
import ManagerDashboard from './pages/ManagerDashboard.jsx'
import SuperAdminDashboard from './pages/SuperAdminDashboard.jsx'

function Shell({ children }) {
  return (
    <div style={{ fontFamily: 'Segoe UI, Tahoma, sans-serif', padding: 24 }}>
      <nav style={{ display: 'flex', gap: 16, marginBottom: 24 }}>
        <Link to="/traffic-officer">شرطي المرور</Link>
        <Link to="/security-officer">ضابط الأمن</Link>
        <Link to="/manager">المدير</Link>
        <Link to="/super-admin">المدير الأعلى</Link>
      </nav>
      {children}
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <Shell>
        <Routes>
          <Route path="/" element={<Navigate to="/traffic-officer" replace />} />
          <Route path="/traffic-officer" element={<TrafficOfficerDashboard />} />
          <Route path="/security-officer" element={<SecurityOfficerDashboard />} />
          <Route path="/manager" element={<ManagerDashboard />} />
          <Route path="/super-admin" element={<SuperAdminDashboard />} />
          <Route path="*" element={<p>404</p>} />
        </Routes>
      </Shell>
    </BrowserRouter>
  )
}
