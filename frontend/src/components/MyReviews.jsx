/**
 * The reviewer's own 3-person-panel assignments (AD-3.5 / AD-3.6).
 * Shows ONLY the plate image - never the model's readings or the other
 * reviewers' answers - so each answer is independent. The server applies
 * 2-of-3 on submission (AD-3.7).
 */
import { useEffect, useState } from 'react'

import { apiFetch, apiJson } from '../lib/apiClient.js'

function Assignment({ a, onDone }) {
  const [img, setImg] = useState('')
  const [gov, setGov] = useState('')
  const [plate, setPlate] = useState('')
  const [msg, setMsg] = useState('')

  useEffect(() => {
    let url = ''
    apiFetch(`/review_panel/assignments/${a.assignment_id}/image`)
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => { if (b) { url = URL.createObjectURL(b); setImg(url) } })
    return () => { if (url) URL.revokeObjectURL(url) }
  }, [a.assignment_id])

  const submit = (unreadable) => {
    const body = unreadable
      ? { submitted_governorate_code: null, submitted_plate_number: null }
      : { submitted_governorate_code: Number(gov), submitted_plate_number: plate }
    apiJson(`/review_panel/assignments/${a.assignment_id}/verify`, { method: 'POST', body: JSON.stringify(body) })
      .then((r) => {
        setMsg(r.panel_status === 'resolved_2of3' ? 'تم اعتماد القراءة باتفاق اثنين من ثلاثة'
          : r.panel_status === 'escalated_all_disagree' ? 'اختلف الثلاثة — صُعّدت للمستوى الأعلى'
          : 'تم الإرسال — بانتظار بقية اللجنة')
        setTimeout(onDone, 1500)
      })
      .catch((e) => setMsg(e.message))
  }

  return (
    <div style={{ border: '1px solid #ccc', padding: 10, marginBottom: 8 }}>
      <div>لجنة #{a.panel_id} — قراءة #{a.plate_read_id} — كاميرا {a.camera_id}</div>
      {img ? <img src={img} alt="اللوحة" style={{ maxHeight: 90, margin: '6px 0', imageRendering: 'pixelated' }} />
           : <p>لا توجد صورة محفوظة لهذه القراءة.</p>}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <input placeholder="رمز المحافظة 1–22" value={gov} onChange={(e) => setGov(e.target.value.replace(/\D/g, ''))} style={{ width: 130 }} />
        <input placeholder="رقم اللوحة (1–6 أرقام)" value={plate} onChange={(e) => setPlate(e.target.value.replace(/\D/g, ''))} style={{ width: 160 }} />
        <button disabled={!gov || !plate} onClick={() => submit(false)}>إرسال قراءتي</button>
        <button onClick={() => submit(true)}>غير مقروءة</button>
      </div>
      {msg && <p>{msg}</p>}
    </div>
  )
}

export default function MyReviews() {
  const [items, setItems] = useState(null)
  const load = () => apiJson('/review_panel/mine').then(setItems).catch(() => setItems([]))
  useEffect(() => {
    load()
    const t = setInterval(load, 10000)
    return () => clearInterval(t)
  }, [])
  return (
    <section style={{ marginBottom: 24 }}>
      <h2>قراءات بانتظار مراجعتي</h2>
      {items && items.length === 0 && <p>لا توجد مهام مراجعة حالياً.</p>}
      {items && items.map((a) => <Assignment key={a.assignment_id} a={a} onDone={load} />)}
    </section>
  )
}
