/**
 * Real data (was: static placeholder text). Backend does the zone-scoping
 * (AD-1.2) - this page just renders whatever /violations/ returns for the
 * logged-in officer, sorted by severity_score (AD-4.1).
 */
import { useEffect, useState } from 'react'

import { apiJson } from '../lib/apiClient.js'
import LiveMonitor from '../components/LiveMonitor.jsx'
import MyReviews from '../components/MyReviews.jsx'

export default function TrafficOfficerDashboard() {
  const [violations, setViolations] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    apiJson('/violations/')
      .then(setViolations)
      .catch((e) => setError(e.message))
  }, [])

  return (
    <section>
      <h1>لوحة شرطي المرور</h1>
      <LiveMonitor />
      <MyReviews />
      <p>المخالفات في نطاقك الجغرافي، مرتبة حسب الخطورة.</p>
      {error && <p style={{ color: 'crimson' }}>{error}</p>}
      {violations === null && !error && <p>جارٍ التحميل...</p>}
      {violations !== null && violations.length === 0 && <p>لا توجد مخالفات حالياً.</p>}
      {violations && violations.length > 0 && (
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead>
            <tr>
              <th style={{ textAlign: 'start' }}>النوع</th>
              <th style={{ textAlign: 'start' }}>درجة الخطورة</th>
              <th style={{ textAlign: 'start' }}>الحالة</th>
            </tr>
          </thead>
          <tbody>
            {violations.map((v) => (
              <tr key={v.violation_id}>
                <td>{v.violation_type}</td>
                <td>{v.severity_score}</td>
                <td>{v.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
