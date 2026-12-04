import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App.jsx'

describe('public and login routes', () => {
  afterEach(() => {
    cleanup()
    localStorage.clear()
    window.history.replaceState({}, '', '/')
  })

  it('serves the landing page at root and keeps user login at /login', async () => {
    const user = userEvent.setup()
    render(<App />)

    expect(screen.getByRole('heading', { name: 'Connecting Academic Activities with Automated Cabinet Access' })).toBeTruthy()
    await user.click(screen.getAllByRole('link', { name: 'Log In' })[0])
    expect(await screen.findByRole('heading', { name: 'Welcome to TapTrack.' })).toBeTruthy()
  })

  it('keeps administrator login on its separate route', () => {
    window.history.replaceState({}, '', '/admin/login')
    render(<App />)

    expect(screen.getByRole('button', { name: 'Log In as Administrator' })).toBeTruthy()
  })
})