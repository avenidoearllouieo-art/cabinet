import { useState } from 'react'
import { ArrowDown, ArrowRight, BookOpen, Check, ChevronDown, CircleHelp, ClipboardCheck, Fingerprint, Menu, ShieldCheck, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import TapTrackLogo from '../components/TapTrackLogo.jsx'

const features = [
  {
    icon: Fingerprint,
    title: 'NFC authentication',
    description: 'Registered cards help identify users at the cabinet and connect each access event to an account.',
  },
  {
    icon: ShieldCheck,
    title: 'Controlled cabinet access',
    description: 'Cabinet access is coordinated with account verification and recorded through the TapTrack platform.',
  },
  {
    icon: ClipboardCheck,
    title: 'Web-based monitoring',
    description: 'Authorized users can review access history and manage academic activities from the web portal.',
  },
]

const steps = [
  ['01', 'Present an NFC card', 'A registered card is scanned at the cabinet reader to identify the account.'],
  ['02', 'Verify access', 'TapTrack checks the card against the account and cabinet records before the access workflow continues.'],
  ['03', 'Review activity', 'Authorized students, instructors, and administrators can follow their related records in the web portal.'],
]

const roles = [
  ['Student', 'View assigned activities, submit coursework, and review personal submission and cabinet history.'],
  ['Instructor', 'Create and publish activities, review submissions, and provide grades and feedback.'],
  ['Administrator', 'Manage accounts and sections, coordinate assignments, and monitor system-wide records.'],
]

const questions = [
  ['Who can use TapTrack?', 'Students, instructors, and administrators use role-specific accounts. The information and actions available depend on the account role.'],
  ['How is cabinet access recorded?', 'A registered NFC card is read by the cabinet service. TapTrack associates the verification result with the relevant access record.'],
  ['Can I reset my password online?', 'Start a password recovery request from the login page. Recovery also requires verification with the registered NFC card at the cabinet.'],
  ['Where can I get help using the portal?', 'Open the User Guide for role-specific instructions for student, instructor, and administrator tasks.'],
]

export default function HomePage() {
  const [menuOpen, setMenuOpen] = useState(false)

  const closeMenu = () => setMenuOpen(false)

  return (
    <div className="landing-page">
      <header className="landing-header">
        <div className="landing-header-inner">
          <Link to="/" className="landing-brand" aria-label="TapTrack home" onClick={closeMenu}>
            <TapTrackLogo className="landing-logo" />
          </Link>

          <button
            type="button"
            className="landing-menu-toggle"
            aria-label={menuOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={menuOpen}
            aria-controls="landing-navigation"
            onClick={() => setMenuOpen((open) => !open)}
          >
            {menuOpen ? <X size={23} aria-hidden="true" /> : <Menu size={23} aria-hidden="true" />}
          </button>

          <nav id="landing-navigation" className={`landing-navigation${menuOpen ? ' is-open' : ''}`} aria-label="Main navigation">
            <a href="#home" onClick={closeMenu}>Home</a>
            <a href="#about" onClick={closeMenu}>About</a>
            <a href="#features" onClick={closeMenu}>Features</a>
            <a href="#faq" onClick={closeMenu}>FAQ</a>
            <Link to="/guide" onClick={closeMenu}>User Guide</Link>
            <Link to="/login" className="landing-nav-login" onClick={closeMenu}>Log In</Link>
          </nav>
        </div>
      </header>

      <main>
        <section id="home" className="landing-hero" aria-labelledby="landing-title">
          <div className="landing-hero-inner">
            <p className="landing-eyebrow">WELCOME TO TAPTRACK</p>
            <h1 id="landing-title">Connecting Academic Activities with Automated Cabinet Access</h1>
            <p className="landing-hero-description">
              An IoT-Based Automated Roll-Up Activity Cabinet with NFC Authentication and Web-Based Monitoring.
            </p>
            <div className="landing-hero-actions">
              <Link to="/login" className="landing-button landing-button-primary">Log In <ArrowRight size={17} aria-hidden="true" /></Link>
              <a href="#about" className="landing-button landing-button-secondary">Learn More <ArrowDown size={17} aria-hidden="true" /></a>
            </div>
          </div>
          <a className="landing-scroll-cue" href="#about" aria-label="Scroll to About TapTrack">
            <span>Explore TapTrack</span><ArrowDown size={16} aria-hidden="true" />
          </a>
        </section>

        <section id="about" className="landing-section landing-about" aria-labelledby="about-title">
          <div className="landing-content-grid">
            <div>
              <p className="landing-section-eyebrow">A connected campus workflow</p>
              <h2 id="about-title">About TapTrack</h2>
            </div>
            <div className="landing-about-copy">
              <p>TapTrack brings physical cabinet access and academic activity management into one role-based platform. NFC identification connects cabinet events with the web portal, giving each authorized user a clear view of the records relevant to them.</p>
              <p>Built as a university capstone project, TapTrack combines a campus cabinet, a local reader service, and a web application for students, instructors, and administrators.</p>
            </div>
          </div>
        </section>

        <section id="features" className="landing-section landing-features" aria-labelledby="features-title">
          <div className="landing-section-heading">
            <p className="landing-section-eyebrow">Designed around accountable access</p>
            <h2 id="features-title">Key Features</h2>
          </div>
          <div className="landing-feature-grid">
            {features.map(({ icon: Icon, title, description }) => (
              <article className="landing-feature" key={title}>
                <span className="landing-feature-icon"><Icon size={22} aria-hidden="true" /></span>
                <h3>{title}</h3>
                <p>{description}</p>
              </article>
            ))}
          </div>
        </section>

        <section className="landing-section landing-process" aria-labelledby="process-title">
          <div className="landing-section-heading">
            <p className="landing-section-eyebrow">From card scan to clear records</p>
            <h2 id="process-title">How It Works</h2>
          </div>
          <ol className="landing-step-list">
            {steps.map(([number, title, description]) => (
              <li className="landing-step" key={number}>
                <span className="landing-step-number">{number}</span>
                <div><h3>{title}</h3><p>{description}</p></div>
              </li>
            ))}
          </ol>
        </section>

        <section className="landing-section landing-roles" aria-labelledby="roles-title">
          <div className="landing-section-heading">
            <p className="landing-section-eyebrow">One platform, distinct responsibilities</p>
            <h2 id="roles-title">Built for the campus community</h2>
          </div>
          <div className="landing-role-grid">
            {roles.map(([role, description]) => (
              <article className="landing-role" key={role}>
                <Check size={18} aria-hidden="true" />
                <div><h3>{role}</h3><p>{description}</p></div>
              </article>
            ))}
          </div>
        </section>

        <section id="faq" className="landing-section landing-faq" aria-labelledby="faq-title">
          <div className="landing-faq-heading">
            <span className="landing-faq-icon"><CircleHelp size={23} aria-hidden="true" /></span>
            <div>
              <p className="landing-section-eyebrow">Helpful information</p>
              <h2 id="faq-title">Frequently Asked Questions</h2>
            </div>
          </div>
          <div className="landing-question-list">
            {questions.map(([question, answer]) => (
              <details key={question}>
                <summary>{question}<ChevronDown size={18} aria-hidden="true" /></summary>
                <p>{answer}</p>
              </details>
            ))}
          </div>
        </section>
      </main>

      <footer className="landing-footer">
        <div className="landing-footer-inner">
          <div className="landing-footer-brand">
            <TapTrackLogo className="landing-footer-logo" />
            <p>Academic activities and cabinet access, connected.</p>
          </div>
          <nav aria-label="Footer navigation">
            <a href="#about">About</a>
            <a href="#features">Features</a>
            <a href="#faq">FAQ</a>
            <Link to="/guide">User Guide <BookOpen size={15} aria-hidden="true" /></Link>
            <Link to="/login">Log In</Link>
          </nav>
          <p className="landing-copyright">© 2026 TapTrack</p>
        </div>
      </footer>
    </div>
  )
}