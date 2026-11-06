/**
 * Real data (was: static placeholder text): region report + the current
 * severity-weight config version (AD-4.4 - versioned, never mutated).
 */
import { useEffect, useState } from 'react'

import { apiJson } from '../lib/apiClient.js'
import MyReviews from '../components/MyReviews.jsx'

export default function ManagerDashboard() {
  const [report, setReport] = useState(null)
  const [severityConfig, setSeverityConfig] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([apiJson('/violations/region-report'), apiJson('/violations/severity-config')])
      .then(([r, cfg]) => {
        setReport(r)
        setSeverityConfig(cfg)
      })
      .catch((e) => setError(e.message))
  }, [])

  return (
    <section>
      <h1>لوحة المدير</h1>
      <MyReviews />
      {error && <p style={{ color: 'crimson' }}>{error}</p>}

      <h2>تقرير المنطقة</h2>
      {report && (
        <div>
          <p>إجمالي المخالفات: {report.total_violations}</p>
          <ul>
            {Object.entries(report.by_status).map(([status, count]) => (
              <li key={status}>{status}: {count}</li>
            ))}
          </ul>
        </div>
      )}

      <h2>إعدادات أوزان الخطورة</h2>
      {severityConfig ? (
        <div>
          <p>الإصدار الحالي: {severityConfig.version_number}</p>
          <pre>{JSON.stringify(severityConfig.weights, null, 2)}</pre>
        </div>
      ) : (
        <p>لا يوجد إعداد فعّال بعد.</p>
      )}
    </section>
  )
}
