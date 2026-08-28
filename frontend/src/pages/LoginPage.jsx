import { useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import { useAuth } from '../lib/authContext.js'

const ROLE_HOME = {
  traffic_officer: '/traffic-officer',
  security_officer: '/security-officer',
  manager: '/manager',
  super_admin: '/super-admin',
}

export default function LoginPage() {
  const { login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const me = await login(username, password)
      const from = location.state && location.state.from ? location.state.from.pathname : ROLE_HOME[me.role]
      navigate(from, { replace: true })
    } catch (err) {
      setError('اسم المستخدم أو كلمة المرور غير صحيحة')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section style={{ maxWidth: 360, margin: '80px auto' }}>
      <h1>تسجيل الدخول - رقيب</h1>
      <form onSubmit={handleSubmit}>
        <div style={{ marginBottom: 12 }}>
          <label>اسم المستخدم</label>
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            style={{ display: 'block', width: '100%', padding: 8 }}
            autoFocus
          />
        </div>
        <div style={{ marginBottom: 12 }}>
          <label>كلمة المرور</label>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            style={{ display: 'block', width: '100%', padding: 8 }}
          />
        </div>
        {error && <p style={{ color: 'crimson' }}>{error}</p>}
        <button type="submit" disabled={busy}>
          {busy ? '...' : 'دخول'}
        </button>
      </form>
    </section>
  )
}
