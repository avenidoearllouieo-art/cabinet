import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import HomePage from './HomePage.jsx'

describe('HomePage', () => {
  afterEach(cleanup)

  it('renders the campus landing content and its public navigation targets', () => {
    render(<MemoryRouter><HomePage /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Connecting Academic Activities with Automated Cabinet Access' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'About TapTrack' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Key Features' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'How It Works' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Frequently Asked Questions' })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Home' }).getAttribute('href')).toBe('#home')
    expect(screen.getAllByRole('link', { name: 'About' }).every((link) => link.getAttribute('href') === '#about')).toBe(true)
    expect(screen.getAllByRole('link', { name: 'Features' }).every((link) => link.getAttribute('href') === '#features')).toBe(true)
    expect(screen.getAllByRole('link', { name: 'FAQ' }).every((link) => link.getAttribute('href') === '#faq')).toBe(true)
    expect(screen.getAllByRole('link', { name: 'User Guide' }).every((link) => link.getAttribute('href') === '/guide')).toBe(true)
    expect(screen.getAllByRole('link', { name: 'Log In' }).every((link) => link.getAttribute('href') === '/login')).toBe(true)
    expect(screen.getByRole('link', { name: 'Learn More' }).getAttribute('href')).toBe('#about')
  })

  it('opens the mobile navigation and closes it after choosing a route', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><HomePage /></MemoryRouter>)

    const menuButton = screen.getByRole('button', { name: 'Open navigation menu' })
    await user.click(menuButton)
    expect(menuButton.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByRole('navigation', { name: 'Main navigation' }).className).toContain('is-open')
    await user.click(screen.getByRole('navigation', { name: 'Main navigation' }).querySelector('a[href="/guide"]'))
    expect(screen.getByRole('button', { name: 'Open navigation menu' }).getAttribute('aria-expanded')).toBe('false')
  })

  it('allows FAQ answers to expand natively', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><HomePage /></MemoryRouter>)
    const question = screen.getByText('Who can use TapTrack?')
    await user.click(question)
    expect(question.closest('details').open).toBe(true)
  })
})