import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import api from '../../services/api.js'
import CabinetRecovery from './CabinetRecovery.jsx'

vi.mock('../../services/api.js', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
const session = { id: 91, station: 'Station 1', session_uuid: '12345678-1234-1234-1234-123456789abc', updated_at: '2026-11-30T00:00:00+00:00', workflow_state: 'idle', eligible: true, participants: ['Test participant'] }

afterEach(() => { cleanup(); vi.resetAllMocks() })

describe('CabinetRecovery', () => {
  it('requires all attestations and explicit confirmation before sending a session-only request', async () => {
    api.get.mockResolvedValueOnce({ data: { sessions: [session], history: [] } }).mockResolvedValueOnce({ data: { sessions: [], history: [] } })
    api.post.mockResolvedValue({ data: {} })
    render(<CabinetRecovery />)
    fireEvent.click(screen.getByRole('button', { name: 'Review cabinet recovery' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Recover session #91' }))
    const submit = screen.getByRole('button', { name: 'Reconcile without motor movement' })
    expect(submit.disabled).toBe(true)
    for (const check of screen.getAllByRole('checkbox')) fireEvent.click(check)
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Inspected closed empty cabinet.' } })
    expect(submit.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Type RECONCILE 91'), { target: { value: 'RECONCILE 91' } })
    expect(submit.disabled).toBe(false)
    fireEvent.click(submit)
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(api.post).toHaveBeenCalledWith('/cabinet-sessions/recovery/', expect.objectContaining({ session_id: 91, session_uuid: session.session_uuid, updated_at: session.updated_at, isolated_and_kiosk_stopped: true, physically_closed_and_secured: true, contents_retrieved_and_authorized: true }))
    expect(await screen.findByText(/Session reconciled/)).toBeTruthy()
  })
  it('does not offer recovery for an active workflow', async () => {
    api.get.mockResolvedValue({ data: { sessions: [{ ...session, workflow_state: 'closing', eligible: false }], history: [] } })
    render(<CabinetRecovery />)
    fireEvent.click(screen.getByRole('button', { name: 'Review cabinet recovery' }))
    expect((await screen.findByRole('button', { name: 'Active workflow — investigate first' })).disabled).toBe(true)
    expect(api.post).not.toHaveBeenCalled()
  })
})
