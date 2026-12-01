import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import UserActionDialog from './UserActionDialog.jsx'

describe('UserActionDialog', () => {
  afterEach(cleanup)

  it('does not expose a manual NFC UID action', () => {
    render(<UserActionDialog action="deactivate" user={{ id: 4, username: 'jordan', nfc_uid: 'OLD-UID' }} onClose={() => {}} />)
    expect(screen.queryByRole('textbox', { name: 'NFC UID' })).toBeNull()
    expect(screen.queryByText(/replace the existing UID/i)).toBeNull()
  })

  it('explains that admin password recovery uses the verified student flow', () => {
    render(<UserActionDialog action="reset_password" user={{ student_id: '000001', username: 'jordan' }} onClose={() => {}} />)
    expect(screen.getByText(/verify their registered NFC card at the cabinet/i)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Open Forgot Password' })).toBeTruthy()
  })

  it('names the affected count and confirms bulk deletion explicitly', () => {
    const onConfirm = vi.fn()
    render(<UserActionDialog action="bulk_delete" count={3} onConfirm={onConfirm} onClose={() => {}} />)

    expect(screen.getByText(/affects 3 selected accounts/i)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Delete accounts' }))
    expect(onConfirm).toHaveBeenCalledOnce()
  })
})