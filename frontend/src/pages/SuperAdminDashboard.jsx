/**
 * Real data (was: static placeholder text): audit log + threshold configs.
 */
import { useEffect, useState } from 'react'

import { apiJson } from '../lib/apiClient.js'
import LiveMonitor from '../components/LiveMonitor.jsx'
import MyReviews from '../components/MyReviews.jsx'

export default function SuperAdminDashboard() {
  const [auditLog, setAuditLog] = useState(null)
  const [thresholds, setThresholds] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([apiJson('/audit/?limit=50'), apiJson('/cameras/threshold-config')])
      .then(([log, th]) => {
        setAuditLog(log)
        setThresholds(th)
      })
      .catch((e) => setError(e.message))
  }, [])

  return (
    <section>
      <h1>لوحة المدير الأعلى</h1>
      <LiveMonitor showVideo showAlerts />
      <MyReviews />
      {error && <p style={{ color: 'crimson' }}>{error}</p>}

      <h2>إعدادات العتبات</h2>
      {thresholds && (
        <ul>
          {thresholds.map((t) => (
            <li key={t.threshold_config_id}>
              {t.module}: auto_pass={t.auto_pass_threshold}, gray_zone_low={t.gray_zone_low}
            </li>
          ))}
        </ul>
      )}

      <h2>سجل التدقيق (آخر 50)</h2>
      {auditLog && (
        <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: 13 }}>
          <thead>
            <tr>
              <th style={{ textAlign: 'start' }}>الإجراء</th>
              <th style={{ textAlign: 'start' }}>المستخدم</th>
              <th style={{ textAlign: 'start' }}>الوقت</th>
            </tr>
          </thead>
          <tbody>
            {auditLog.map((a) => (
              <tr key={a.audit_id}>
                <td>{a.action_type}</td>
                <td>{a.user_id ?? 'نظام'}</td>
                <td>{a.created_at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
