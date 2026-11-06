/**
 * Real data (was: static placeholder text): blacklist, blacklist-hit
 * alerts (AD-2.4 - suspected matches included, rendered visually distinct),
 * and camera positions (live-tracking endpoint - see its own docstring:
 * positions only, no live video pipeline yet).
 */
import { useEffect, useState } from 'react'

import { apiJson } from '../lib/apiClient.js'
import LiveMonitor from '../components/LiveMonitor.jsx'
import MyReviews from '../components/MyReviews.jsx'

export default function SecurityOfficerDashboard() {
  const [blacklist, setBlacklist] = useState(null)
  const [alerts, setAlerts] = useState(null)
  const [cameras, setCameras] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([apiJson('/blacklist/'), apiJson('/blacklist/alerts'), apiJson('/cameras/live-tracking')])
      .then(([bl, al, cam]) => {
        setBlacklist(bl)
        setAlerts(al)
        setCameras(cam)
      })
      .catch((e) => setError(e.message))
  }, [])

  return (
    <section>
      <h1>لوحة ضابط الأمن</h1>
      <LiveMonitor showVideo showAlerts />
      <MyReviews />
      {error && <p style={{ color: 'crimson' }}>{error}</p>}

      <h2>تنبيهات التطابق</h2>
      {alerts === null && !error && <p>جارٍ التحميل...</p>}
      {alerts && alerts.length === 0 && <p>لا توجد تنبيهات حالياً.</p>}
      {alerts && alerts.map((a) => (
        <div
          key={a.match_id}
          style={{
            padding: 8,
            marginBottom: 6,
            border: '2px solid',
            borderColor: a.match_type === 'confirmed_full' ? 'crimson' : 'orange',
          }}
        >
          {/* AD-2.4: suspected_partial must render visually distinct from confirmed */}
          {a.match_type === 'confirmed_full' ? 'تطابق مؤكد' : 'تطابق مشتبه به (جزئي)'} — blacklist #{a.blacklist_id}
        </div>
      ))}

      <h2>القائمة السوداء</h2>
      {blacklist && (
        <ul>
          {blacklist.map((b) => (
            <li key={b.blacklist_id}>
              محافظة {b.governorate_code} — {b.plate_number} {b.reason ? `(${b.reason})` : ''}
            </li>
          ))}
        </ul>
      )}

      <h2>مواقع الكاميرات</h2>
      {cameras && <p>{cameras.cameras.length} كاميرا نشطة. {cameras.note}</p>}
    </section>
  )
}
