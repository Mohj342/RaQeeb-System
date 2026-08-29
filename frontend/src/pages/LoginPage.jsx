import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useAuth } from '../lib/authContext.js'

const ROLE_HOME = {
  traffic_officer: '/traffic-officer',
  security_officer: '/security-officer',
  manager: '/manager',
  super_admin: '/super-admin',
}

export default function LoginPage() {
  const { user, status, login } = useAuth()
  const navigate = useNavigate()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  // Real bug found via live browser testing, NOT a timing race: react-
  // router-dom's `state.from` (set by ProtectedRoute's anonymous-redirect,
  // e.g. "you were on /manager when your session expired") gets stamped
  // onto the /login history entry with `replace: true` - and a browser
  // reload of that SAME url PRESERVES that history state across the
  // reload (standard behavior; state belongs to the history entry, not
  // the page instance). So a later, different login on that same reloaded
  // /login page picked up the PREVIOUS session's stale destination and
  // got correctly 403'd there, since the two roles don't match. This app
  // has exactly one fixed home page per role (no shared multi-role pages),
  // so there is no legitimate "return to where you came from" case here -
  // always resolve strictly from the just-authenticated user's own role.
  useEffect(() => {
    if (status === 'authenticated' && user) {
      navigate(ROLE_HOME[user.role] || '/', { replace: true })
    }
  }, [status, user, navigate])

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const me = await login(username, password)
      navigate(ROLE_HOME[me.role] || '/', { replace: true })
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
