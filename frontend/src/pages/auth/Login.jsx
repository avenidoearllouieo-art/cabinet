import { useState } from 'react'
import { Activity, Eye, EyeOff, LockKeyhole, Radio, ShieldCheck, UserRound } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import api from '../../services/api.js'
import TapTrackLogo from '../../components/TapTrackLogo.jsx'
import { FormField, InlineFeedback } from '../../components/forms/FormPrimitives.jsx'

export default function Login({ administratorOnly = false }) {
  const navigate = useNavigate()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)

  const handleSubmit = async (event) => {
    event.preventDefault()

    if (isSubmitting) return

    const trimmedUsername = username.trim()
    if (!trimmedUsername || !password) {
      setError(
        !trimmedUsername && !password
          ? 'Enter your username and password.'
          : !trimmedUsername
            ? 'Enter your username.'
            : 'Enter your password.',
      )
      return
    }

    setError('')
    setIsSubmitting(true)

    try {
      const response = await api.post('/auth/login/', {
        username: trimmedUsername,
        password,
        ...(administratorOnly ? { expected_role: 'admin' } : {}),
      })

      const { access, refresh, user } = response.data

      if (!user || !user.role) {
        setError('We could not verify your account. Please try again.')
        return
      }

      const allowedRoles = administratorOnly ? ['admin'] : ['student', 'instructor']
      if (!allowedRoles.includes(user.role)) {
        setError(
          administratorOnly
            ? 'This account is not an administrator account.'
            : 'Administrators must use the Administrator Login.',
        )
        return
      }

      localStorage.setItem('access', access)
      localStorage.setItem('refresh', refresh)
      localStorage.setItem('user', JSON.stringify(user))
      api.defaults.headers.common.Authorization = `Bearer ${access}`

      if (user.role === 'admin') navigate('/admin/dashboard')
      else if (user.role === 'instructor') navigate('/instructor/dashboard')
      else navigate('/student/dashboard')
    } catch (loginError) {
      setError(
        loginError.response?.status === 429
          ? 'Too many sign-in attempts. Please wait a moment and try again.'
          : loginError.response
            ? 'Invalid username or password. Please try again.'
            : 'Unable to reach TapTrack. Check your connection and try again.',
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <main className="login-shell">
      <section className="login-brand-panel" aria-label="About TapTrack">
        <div className="login-brand-inner">
          <div className="login-brand-copy">
            <div className="login-logo-plate">
              <TapTrackLogo className="login-wordmark" />
            </div>
            <p className="login-eyebrow">CABINET ACCESS PLATFORM</p>
            <h2>Access, accounted for.</h2>
            <p className="login-brand-description">
              A connected cabinet experience built around clear identity, controlled access, and accountable records.
            </p>
          </div>

          <div className="login-cabinet-illustration" role="img" aria-label="Illustration of an automated roll-up cabinet with an NFC reader">
            <div className="cabinet-art-top" />
            <div className="cabinet-art-body">
              <div className="cabinet-art-opening">
                <div className="cabinet-art-shutter" />
                <div className="cabinet-art-reader"><span /></div>
              </div>
              <div className="cabinet-art-base" />
            </div>
            <div className="cabinet-art-feet"><span /><span /></div>
            <div className="cabinet-art-signal"><i /><i /><i /></div>
          </div>

          <ul className="login-feature-list">
            <li><Radio aria-hidden="true" /><span>NFC Authentication</span></li>
            <li><ShieldCheck aria-hidden="true" /><span>Controlled Cabinet Access</span></li>
            <li><Activity aria-hidden="true" /><span>Web-Based Monitoring</span></li>
          </ul>
        </div>
      </section>

      <section className="login-form-panel" aria-labelledby="login-heading">
        <div className="login-form-wrap">
          <header className="login-form-header">
            <p className="login-form-eyebrow">TAPTRACK PORTAL</p>
            <h1 id="login-heading">Welcome to TapTrack.</h1>
            <p>{administratorOnly ? 'Administrator sign in' : 'Sign in to access your TapTrack cabinet.'}</p>
          </header>

          <form className="login-form" onSubmit={handleSubmit} noValidate aria-busy={isSubmitting}>
            <FormField label="Username" required>
              {({ id }) => (
                <div className="login-field">
                  <UserRound aria-hidden="true" />
                  <input
                    id={id}
                    type="text"
                    value={username}
                    onChange={(event) => {
                      setUsername(event.target.value)
                      setError('')
                    }}
                    className="login-input"
                    placeholder="Enter your assigned username"
                    autoComplete="username"
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? 'login-error' : undefined}
                    required
                  />
                </div>
              )}
            </FormField>

            <FormField label="Password" required>
              {({ id }) => (
                <div className="login-field">
                  <LockKeyhole aria-hidden="true" />
                  <input
                    id={id}
                    type={showPassword ? 'text' : 'password'}
                    value={password}
                    onChange={(event) => {
                      setPassword(event.target.value)
                      setError('')
                    }}
                    className="login-input"
                    placeholder="Enter your password"
                    autoComplete="current-password"
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? 'login-error' : undefined}
                    required
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((visible) => !visible)}
                    className="login-password-toggle"
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                  >
                    {showPassword ? <EyeOff aria-hidden="true" /> : <Eye aria-hidden="true" />}
                  </button>
                </div>
              )}
            </FormField>

            <div className="login-forgot-row">
              <Link to="/forgot-password" className="login-text-link">Forgot password?</Link>
            </div>

            <div id="login-error" className="login-feedback">
              <InlineFeedback>{error}</InlineFeedback>
            </div>

            <button
              type="submit"
              disabled={isSubmitting}
              className="login-submit"
            >
              {isSubmitting ? (
                <>
                  <span className="login-spinner" aria-hidden="true" />
                  <span>Logging in...</span>
                </>
              ) : (
                administratorOnly ? 'Log In as Administrator' : 'Log In'
              )}
            </button>

            {administratorOnly ? (
              <Link to="/login" className="login-admin-link">← Return to User Login</Link>
            ) : (
              <Link to="/admin/login" className="login-admin-link">Administrator Login</Link>
            )}
          </form>

          <footer className="login-footer">
            <nav aria-label="TapTrack information">
              <Link to="/guide" className="login-text-link">User Guide</Link>
              <span aria-hidden="true">·</span>
              <Link to="/about" className="login-text-link">About TapTrack</Link>
            </nav>
            <p>© 2026 TapTrack</p>
          </footer>
        </div>
      </section>
    </main>
  )
}
