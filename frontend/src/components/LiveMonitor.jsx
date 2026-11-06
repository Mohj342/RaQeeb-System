/**
 * Live monitoring panel.
 *
 *  - Real-time feed over WebSocket (/api/v1/live/ws): plate reads for every
 *    role (traffic officer: own zone only, enforced by the server) and
 *    blacklist-match alerts for security_officer / super_admin only.
 *  - Live video (showVideo): the dashboard exchanges its JWT for a short
 *    single-camera ticket (audited), then shows the server-proxied MJPEG.
 *    Only security_officer / super_admin may open it (rbac_matrix "View
 *    live tracking") - the server enforces this, the prop only hides UI.
 *  - AD-2.4: suspected matches are drawn visually distinct from confirmed.
 */
import { useEffect, useRef, useState } from 'react'

import { apiJson, getAccessToken } from '../lib/apiClient.js'

const DECISION_LABEL = {
  auto_pass: 'قبول آلي',
  partial_suspected: 'قراءة جزئية — للمراجعة',
  panel_resolved: 'حسمتها اللجنة',
  panel_escalated: 'صُعّدت',
}

function readLabel(r) {
  if (r.decision_path === 'auto_pass') return `محافظة ${r.governorate_code} — ${r.plate_number}`
  if (r.read_status === 'failed') return 'تعذّرت القراءة'
  return 'غير مؤكدة'
}

export default function LiveMonitor({ showVideo = false, showAlerts = false }) {
  const [cameras, setCameras] = useState([])
  const [camId, setCamId] = useState(null)
  const [videoUrl, setVideoUrl] = useState('')
  const [videoErr, setVideoErr] = useState('')
  const [feed, setFeed] = useState([])
  const [alerts, setAlerts] = useState([])
  const [wsState, setWsState] = useState('connecting')
  const wsRef = useRef(null)
  const stopRef = useRef(false)

  // initial history so the page is not empty before the first live event
  useEffect(() => {
    apiJson('/plate-reads/recent?limit=20').then(setFeed).catch(() => {})
  }, [])

  // WebSocket with automatic reconnect (the access token lives 15 min; a
  // REST call first lets apiClient refresh it before reconnecting)
  useEffect(() => {
    stopRef.current = false
    let timer = null
    const connect = async () => {
      try { await apiJson('/auth/me') } catch (e) { /* handled by auth context */ }
      const token = getAccessToken()
      if (!token || stopRef.current) return
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${window.location.host}/api/v1/live/ws?token=${encodeURIComponent(token)}`)
      wsRef.current = ws
      ws.onopen = () => setWsState('live')
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'plate_read') {
          setFeed((f) => [msg, ...f.filter((x) => x.plate_read_id !== msg.plate_read_id)].slice(0, 30))
        } else if (msg.type === 'blacklist_match') {
          setAlerts((a) => [msg, ...a].slice(0, 20))
        }
      }
      ws.onclose = () => {
        setWsState('reconnecting')
        if (!stopRef.current) timer = setTimeout(connect, 3000)
      }
    }
    connect()
    const ping = setInterval(() => { if (wsRef.current?.readyState === 1) wsRef.current.send('ping') }, 25000)
    return () => {
      stopRef.current = true
      clearTimeout(timer)
      clearInterval(ping)
      wsRef.current?.close()
    }
  }, [])

  useEffect(() => {
    if (!showVideo) return
    apiJson('/live/cameras').then((c) => {
      setCameras(c)
      if (c.length) setCamId(c[0].camera_id)
    }).catch((e) => setVideoErr(e.message))
  }, [showVideo])

  // Opening the live stream is sensitive access: the server requires a
  // reason (at least 5 characters) and stores it in the audit log. The
  // stream is therefore opened only by an explicit action, never on load.
  const [reason, setReason] = useState('')
  const reasonOk = reason.trim().length >= 5
  const openVideo = (id) => {
    setVideoErr('')
    if (!reasonOk) {
      setVideoErr('اكتب سبب فتح البث (5 أحرف على الأقل) — يُحفظ في سجل التدقيق')
      return
    }
    apiJson(`/live/cameras/${id}/ticket`, { method: 'POST', body: JSON.stringify({ reason: reason.trim() }) })
      .then((t) => setVideoUrl(t.url))
      .catch((e) => setVideoErr(e.message))
  }
  // switching camera closes the current stream; the user opens the new one
  useEffect(() => { setVideoUrl('') }, [camId])

  return (
    <section style={{ marginBottom: 24 }}>
      <h2>المراقبة الحية <small style={{ fontSize: 12, color: wsState === 'live' ? 'green' : 'orange' }}>
        ● {wsState === 'live' ? 'متصل' : 'جارٍ الاتصال'}</small></h2>

      {showAlerts && alerts.map((a) => (
        <div key={a.match_id} style={{
          padding: 12, marginBottom: 8, color: '#fff', fontWeight: 'bold',
          background: a.match_type === 'confirmed_full' ? 'crimson' : 'darkorange',
        }}>
          {a.match_type === 'confirmed_full' ? '🚨 تطابق مؤكد مع القائمة السوداء' : '⚠️ تطابق مشتبه به (قراءة جزئية — يحتاج تأكيدًا بصريًا)'}
          {' — '}محافظة {a.governorate_code} / {a.plate_number}
          {a.reason ? ` — ${a.reason}` : ''} — كاميرا {a.camera_id} — زمن المطابقة {a.match_latency_ms} ms
        </div>
      ))}

      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
        {showVideo && (
          <div style={{ flex: '1 1 480px', minWidth: 320 }}>
            {cameras.length > 1 && (
              <select value={camId || ''} onChange={(e) => setCamId(Number(e.target.value))}>
                {cameras.map((c) => <option key={c.camera_id} value={c.camera_id}>كاميرا {c.camera_id}</option>)}
              </select>
            )}
            {videoErr && <p style={{ color: 'crimson' }}>{videoErr}</p>}
            {videoUrl && (
              <img src={videoUrl} alt="البث الحي" style={{ width: '100%', background: '#111', minHeight: 240 }}
                   onError={() => setVideoErr('البث غير متاح الآن — تأكد أن نافذة الكاميرا والذكاء تعمل، ثم أعد التحميل')} />
            )}
            {camId && (
              <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
                <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500}
                       placeholder="سبب فتح البث (إلزامي، يُحفظ في سجل التدقيق)"
                       style={{ flex: '1 1 240px' }} />
                <button onClick={() => openVideo(camId)} disabled={!reasonOk}>
                  {videoUrl ? 'إعادة فتح البث' : 'فتح البث'}
                </button>
              </div>
            )}
          </div>
        )}

        <div style={{ flex: '1 1 360px', minWidth: 300 }}>
          <h3>آخر القراءات</h3>
          {feed.length === 0 && <p>لا توجد قراءات بعد.</p>}
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <tbody>
              {feed.map((r) => (
                <tr key={r.plate_read_id} style={{ borderBottom: '1px solid #ddd',
                  background: r.matches?.length ? '#ffe5e5' : r.decision_path === 'auto_pass' ? '#e8f6e8' : '#fff6e5' }}>
                  <td>#{r.plate_read_id}</td>
                  <td>كاميرا {r.camera_id}</td>
                  <td dir="ltr">EN {r.western_read || '-'} / AR {r.arabic_read || '-'}</td>
                  <td><b>{readLabel(r)}</b></td>
                  <td>{DECISION_LABEL[r.decision_path] || (r.panel_id ? `لجنة #${r.panel_id}` : 'بانتظار المراجعة')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  )
}
