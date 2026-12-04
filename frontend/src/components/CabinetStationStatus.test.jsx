import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import api from '../services/api.js'
import CabinetStationStatus from './CabinetStationStatus.jsx'

vi.mock('../services/api.js', () => ({ default: { get: vi.fn() } }))

describe('CabinetStationStatus', () => {
  afterEach(() => {
    cleanup()
    vi.resetAllMocks()
  })

  it('does not present an unknown station as available or a participant count as a user', async () => {
    api.get.mockResolvedValue({ data: { stations: [
      { station: 'Station 1', status: 'OCCUPIED', active_session: { participant_count: 0, opened_at: '2026-10-10T10:00:00Z' } },
      { station: 'Station 2', status: 'UNKNOWN', active_session: null },
    ] } })
    render(<CabinetStationStatus detailLevel="instructor" />)

    expect(await screen.findByText('Identity not recorded')).toBeTruthy()
    expect(screen.getByText('STATUS UNKNOWN')).toBeTruthy()
    expect(screen.queryByText('AVAILABLE')).toBeNull()
    expect(screen.queryByText('Opened by 0')).toBeNull()
  })

  it('shows Offline when a refresh cannot confirm station status', async () => {
    api.get.mockRejectedValue(new Error('offline'))
    render(<CabinetStationStatus detailLevel="instructor" />)

    expect(await screen.findByText('Station status is currently unavailable.')).toBeTruthy()
    expect(screen.getByText(/Offline/)).toBeTruthy()
  })

  it.each(['admin', 'instructor', 'student'])(
    'separates logical availability from hardware readiness for %s',
    async (detailLevel) => {
      api.get.mockResolvedValue({ data: { stations: [
        {
          station: 'Station 1',
          status: 'UNKNOWN',
          logical_status: 'AVAILABLE',
          hardware_status: 'UNVERIFIED',
          active_session: null,
        },
      ] } })

      render(<CabinetStationStatus detailLevel={detailLevel} />)

      expect(await screen.findByText('AVAILABLE')).toBeTruthy()
      expect(screen.getByText('No active session')).toBeTruthy()
      if (detailLevel === 'admin') {
        expect(screen.getByText('Hardware readiness could not be verified.')).toBeTruthy()
      } else {
        expect(screen.queryByText('Hardware readiness could not be verified.')).toBeNull()
      }
      expect(screen.queryByText('STATUS UNKNOWN')).toBeNull()
    }
  )

  it('preserves occupied status when hardware is unverified', async () => {
    api.get.mockResolvedValue({ data: { stations: [
      {
        station: 'Station 1',
        status: 'OCCUPIED',
        logical_status: 'OCCUPIED',
        hardware_status: 'UNVERIFIED',
        active_session: { participant_count: 1 },
      },
    ] } })

    render(<CabinetStationStatus detailLevel="admin" />)

    expect(await screen.findByText('OCCUPIED')).toBeTruthy()
    expect(screen.getByText('Hardware readiness could not be verified.')).toBeTruthy()
    expect(screen.queryByText('AVAILABLE')).toBeNull()
  })

  it('does not mark genuinely unknown occupancy as available', async () => {
    api.get.mockResolvedValue({ data: { stations: [
      {
        station: 'Station 1',
        status: 'UNKNOWN',
        logical_status: 'UNKNOWN',
        hardware_status: 'UNVERIFIED',
        active_session: null,
      },
    ] } })

    render(<CabinetStationStatus detailLevel="admin" />)

    expect(await screen.findByText('STATUS UNKNOWN')).toBeTruthy()
    expect(screen.queryByText('AVAILABLE')).toBeNull()
  })

})
