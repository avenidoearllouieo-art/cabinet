import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App.jsx'

function jsonResponse(payload, status = 200) {
  const body = JSON.stringify(payload)
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
    text: async () => body,
  }
}

function readyHardwareStatus() {
  return jsonResponse({
    service: 'ready',
    reader_connected: true,
    mode: 'hardware',
    motor: {
      armed: true,
      actuation_enabled: true,
      serial_connection: 'connected',
      safety_recovery_required: false,
      stop_latched: false,
      blocked_stations: {},
    },
  })
}

function createFetchForStation(station, djangoEventId, { photoAvailable = false, unregistered = false, enrollmentStatus = 'pending' } = {}) {
  let photoStatusReads = 0
  let workflowStarted = false
  const fetcher = vi.fn(async (url, options = {}) => {
    const requestUrl = String(url)
    if (requestUrl === 'http://localhost:3000/nfc-bridge/nfc/status') {
      return readyHardwareStatus()
    }
    if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method !== 'POST') {
      return jsonResponse({
        mode: 'hardware',
        cabinet_name: 'Cabinet 1',
        stations: ['Station 1', 'Station 2'].map((name) => ({
          name,
          status: 'available',
          session: null,
        })),
      })
    }
    if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method === 'POST') {
      const request = JSON.parse(options.body)
      if (request.command === 'open') workflowStarted = true
      const workflowState = {
        open: ['open', 'opening'],
        finish_open: ['open', 'idle'],
        start_close: ['open', 'closing'],
        finish_close: ['closed', 'idle'],
        cancel: ['closed', 'opening'],
      }[request.command] || ['open', 'idle']
      return jsonResponse({
        mode: 'hardware',
        station: request.station,
        session: {
          id: `session-${request.station}`,
          station: request.station,
          status: workflowState[0],
          workflow_state: workflowState[1],
          opened_by: [],
          closed_by: [],
        },
      })
    }
    if (requestUrl.startsWith('http://localhost:3000/nfc-bridge/enrollment/status')) {
      return jsonResponse({ status: enrollmentStatus })
    }
    if (requestUrl.startsWith('http://localhost:3000/nfc-bridge/api/scans')) {
      const scanParams = new URL(requestUrl).searchParams
      if (scanParams.has('tail')) return jsonResponse({ events: [], next_cursor: 0, has_more: false })
      const after = Number(scanParams.get('after'))
      const events = workflowStarted && after < 1
        ? [{
          event_id: 1,
          uid: `REAL-BRIDGE-${station.replace(' ', '-')}`,
          status: unregistered ? 'unregistered' : 'registered',
          name: `${station} Student`,
          student_id: `${station.replace(' ', '')}-STUDENT`,
          role: 'student',
          ...(unregistered ? {
            registration_required: true,
            registration_url: 'https://portal.example/register?token=fixture-token',
          } : {}),
          django_response: { event_id: djangoEventId },
        }]
        : []
      return jsonResponse({
        events,
        next_cursor: events.length ? 1 : after,
        has_more: false,
      })
    }
    if (requestUrl === `/api/access-logs/${djangoEventId}/photo/`) {
      if (photoAvailable) {
        photoStatusReads += 1
        return jsonResponse(photoStatusReads === 1
          ? {
            event_id: djangoEventId,
            capture_status: 'pending',
            image_available: false,
            image_endpoint: null,
          }
          : {
            event_id: djangoEventId,
            capture_status: 'success',
            image_available: true,
            image_endpoint: `/api/access-logs/${djangoEventId}/photo/image/`,
          })
      }
      return jsonResponse({ error: 'Photo service unavailable.' }, 503)
    }
    if (requestUrl === `/api/access-logs/${djangoEventId}/photo/image/`) {
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'image/jpeg' },
        blob: async () => new Blob([new Uint8Array([0xff, 0xd8, 0xff])], { type: 'image/jpeg' }),
      }
    }
    throw new Error(`Unexpected Cabinet integration request: ${url}`)
  })
  return fetcher
}

function createFetchForCloseStation(djangoEventId, memberUid) {
  let closingStarted = false
  return vi.fn(async (url, options = {}) => {
    const requestUrl = String(url)
    if (requestUrl === 'http://localhost:3000/nfc-bridge/nfc/status') {
      return readyHardwareStatus()
    }
    if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method !== 'POST') {
      return jsonResponse({
        mode: 'hardware',
        cabinet_name: 'Cabinet 1',
        stations: [
          { name: 'Station 1', status: 'available', session: null },
          {
            name: 'Station 2',
            status: 'occupied',
            session: {
              id: 'session-Station 2',
              station: 'Station 2',
              status: 'open',
              workflow_state: 'idle',
              opened_by: [{ uid: memberUid, studentId: 'Station2-STUDENT', fullName: 'Station 2 Student' }],
              closed_by: [],
            },
          },
        ],
      })
    }
    if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method === 'POST') {
      if (JSON.parse(options.body).command === 'start_close') closingStarted = true
      return jsonResponse({
        mode: 'hardware',
        station: 'Station 2',
        session: {
          id: 'session-Station 2',
          station: 'Station 2',
          status: 'open',
          workflow_state: 'closing',
          opened_by: [{ uid: memberUid, studentId: 'Station2-STUDENT', fullName: 'Station 2 Student' }],
          closed_by: [],
        },
      })
    }
    if (requestUrl.startsWith('http://localhost:3000/nfc-bridge/api/scans')) {
      const scanParams = new URL(requestUrl).searchParams
      if (scanParams.has('tail')) return jsonResponse({ events: [], next_cursor: 0, has_more: false })
      const after = Number(scanParams.get('after'))
      const events = closingStarted && after < 1
        ? [{
          event_id: 1,
          uid: memberUid,
          status: 'registered',
          name: 'Station 2 Student',
          student_id: 'Station2-STUDENT',
          role: 'student',
          django_response: { event_id: djangoEventId },
        }]
        : []
      return jsonResponse({
        events,
        next_cursor: events.length ? 1 : after,
        has_more: false,
      })
    }
    if (requestUrl === `/api/access-logs/${djangoEventId}/photo/`) {
      return jsonResponse({ error: 'Photo service unavailable.' }, 503)
    }
    throw new Error(`Unexpected Cabinet close integration request: ${url}`)
  })
}

describe('Cabinet photo scan integration', () => {
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    window.localStorage.clear()
  })

  it.each([
    ['Station 1', 4101],
    ['Station 2', 4202],
  ])('keeps %s attendance when the photo status API fails', async (station, djangoEventId) => {
    const fetcher = createFetchForStation(station, djangoEventId)
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    render(<App />)

    await waitFor(() => expect(screen.getByRole('button', { name: /open cabinet/i }).disabled).toBe(false))
    await user.click(await screen.findByRole('button', { name: /open cabinet/i }))
    await user.click(screen.getByText(station.toUpperCase()).closest('button'))

    await waitFor(() => expect(screen.getAllByText(`${station} Student`).length).toBeGreaterThanOrEqual(2))
    expect(await screen.findByText('Participants scanned: 1')).toBeTruthy()
    expect(screen.queryByText('Photo Captured')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(fetcher.mock.calls.some(([url]) => String(url).endsWith('/photo/capture'))).toBe(false)
  })

  it('leaves live-scan photo capture to the Pi', async () => {
    const djangoEventId = 4303
    const fetcher = createFetchForStation('Station 1', djangoEventId, { photoAvailable: true })
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    render(<App />)

    await waitFor(() => expect(screen.getByRole('button', { name: /open cabinet/i }).disabled).toBe(false))
    await user.click(await screen.findByRole('button', { name: /open cabinet/i }))
    await user.click(screen.getByText('STATION 1').closest('button'))

    expect(screen.queryByText('Photo Captured')).toBeNull()
    expect(fetcher.mock.calls.some(([url]) => String(url).endsWith('/photo/capture'))).toBe(false)
  })

  it('reports open workflow completion without claiming physical movement', async () => {
    const fetcher = createFetchForStation('Station 1', 4304)
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    render(<App />)

    await waitFor(() => expect(screen.getByRole('button', { name: /open cabinet/i }).disabled).toBe(false))
    await user.click(await screen.findByRole('button', { name: /open cabinet/i }))
    await user.click(screen.getByText('STATION 1').closest('button'))
    await user.click(await screen.findByRole('button', { name: 'CONTINUE' }))
    await user.click(await screen.findByRole('button', { name: 'OPEN CABINET' }))

    expect(await screen.findByRole('heading', { name: 'Open Workflow Complete' })).toBeTruthy()
    expect(screen.getByText(/physical shutter movement was not verified/i)).toBeTruthy()
  })

  it('detects completed registration through the Pi bridge and removes the QR', async () => {
    const fetcher = createFetchForStation('Station 1', 4305, { unregistered: true, enrollmentStatus: 'completed' })
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    const { container } = render(<App />)

    await waitFor(() => expect(screen.getByRole('button', { name: /open cabinet/i }).disabled).toBe(false))
    await user.click(await screen.findByRole('button', { name: /open cabinet/i }))
    await user.click(screen.getByText('STATION 1').closest('button'))

    expect(await screen.findByRole('heading', { name: 'ID Card Registered' })).toBeTruthy()
    expect(container.querySelector('.registration-qr svg')).toBeNull()
    expect(fetcher.mock.calls.some(([url]) => (
      String(url) === 'http://localhost:3000/nfc-bridge/enrollment/status?token=fixture-token'
    ))).toBe(true)
    expect(screen.getByRole('button', { name: 'Back to Card Tapping' })).toBeTruthy()
  })

  it('uses Django registration URLs for the QR link without applying a Cabinet URL override', async () => {
    const registrationUrl = 'https://frontend.example/register?token=enrollment-token-123'
    let workflowStarted = false
    const fetcher = vi.fn(async (url, options = {}) => {
      const requestUrl = String(url)
      if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method !== 'POST') {
        return jsonResponse({
          mode: 'hardware',
          cabinet_name: 'Cabinet 1',
          stations: ['Station 1', 'Station 2'].map((name) => ({ name, status: 'available', session: null })),
        })
      }
      if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method === 'POST') {
        const request = JSON.parse(options.body)
        if (request.command === 'open') workflowStarted = true
        return jsonResponse({
          mode: 'hardware',
          station: request.station,
          session: {
            id: `session-${request.station}`,
            station: request.station,
            status: 'open',
            workflow_state: 'opening',
            opened_by: [],
            closed_by: [],
          },
        })
      }
      if (requestUrl.startsWith('http://localhost:3000/nfc-bridge/api/scans')) {
        const scanParams = new URL(requestUrl).searchParams
        if (scanParams.has('tail')) return jsonResponse({ events: [], next_cursor: 0, has_more: false })
        const after = Number(scanParams.get('after'))
        const events = workflowStarted && after < 1
          ? [{
            event_id: 1,
            uid: 'UNREGISTERED-TEST-FIXTURE',
            status: 'unregistered',
            registration_required: true,
            registration_url: registrationUrl,
            django_response: { event_id: 5101 },
          }]
          : []
        return jsonResponse({ events, next_cursor: events.length ? 1 : after, has_more: false })
      }
      if (requestUrl === 'http://localhost:3000/nfc-bridge/nfc/status') {
        return readyHardwareStatus()
      }
      if (requestUrl === '/api/access-logs/5101/photo/') return jsonResponse({ error: 'Photo unavailable.' }, 503)
      throw new Error(`Unexpected Cabinet integration request: ${url}`)
    })
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    const { container } = render(<App />)

    await waitFor(() => expect(screen.getByRole('button', { name: /open cabinet/i }).disabled).toBe(false))
    await user.click(await screen.findByRole('button', { name: /open cabinet/i }))
    await user.click(screen.getByText('STATION 1').closest('button'))

    await waitFor(() => expect(container.querySelector('.registration-qr svg')).toBeTruthy())
    expect(screen.queryByTitle('NFC card registration')).toBeNull()
    expect(screen.queryByRole('button', { name: 'REGISTER ID CARD' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Cancel Registration' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'SKIP FOR NOW' })).toBeNull()
  })

  it('records Station 2 closing attendance when the photo status API fails', async () => {
    const memberUid = 'UID-STATION-2-MEMBER'
    const fetcher = createFetchForCloseStation(5202, memberUid)
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    render(<App />)

    await waitFor(() => expect(document.querySelector('.app-root')?.getAttribute('data-motor-ready')).toBe('true'))
    await user.click(await screen.findByRole('button', { name: /close cabinet/i }))
    await user.click(await screen.findByRole('button', { name: /close station 2/i }))

    await waitFor(() => {
      const closingCountRow = screen.getAllByText('Closing attendance')
        .map((label) => label.closest('.confirm-row'))
        .find(Boolean)
      expect(within(closingCountRow).getByText('1')).toBeTruthy()
    })
    expect(screen.queryByText('Photo Captured')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('keeps attendance details visible on the closed-session result screen', async () => {
    const member = { uid: 'MEMBER-UID-200', studentId: 'MEMBER-200', fullName: 'Riley Member' }
    const openedSession = {
      id: 'session-Station 2',
      station: 'Station 2',
      status: 'open',
      workflow_state: 'idle',
      opened_at: '2026-10-15T10:00:00Z',
      opened_by: [member],
      closed_by: [],
    }
    let closingStarted = false
    const fetcher = vi.fn(async (url, options = {}) => {
      const requestUrl = String(url)
      if (requestUrl === 'http://localhost:3000/nfc-bridge/nfc/status') {
        return readyHardwareStatus()
      }
      if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method !== 'POST') {
        return jsonResponse({
          mode: 'hardware',
          cabinet_name: 'Cabinet 1',
          stations: [
            { name: 'Station 1', status: 'available', session: null },
            { name: 'Station 2', status: 'occupied', session: openedSession },
          ],
        })
      }
      if (requestUrl === 'http://localhost:3000/nfc-bridge/cabinet/workflow' && options.method === 'POST') {
        const { command } = JSON.parse(options.body)
        if (command === 'start_close') closingStarted = true
        const session = command === 'finish_close'
          ? { ...openedSession, status: 'closed', workflow_state: 'idle', closed_at: '2026-10-15T10:30:00Z', closed_by: [member] }
          : { ...openedSession, workflow_state: 'closing' }
        return jsonResponse({ mode: 'hardware', station: 'Station 2', session })
      }
      if (requestUrl.startsWith('http://localhost:3000/nfc-bridge/api/scans')) {
        const scanParams = new URL(requestUrl).searchParams
        if (scanParams.has('tail')) return jsonResponse({ events: [], next_cursor: 0, has_more: false })
        const after = Number(scanParams.get('after'))
        const events = closingStarted && after < 1
          ? [{
            event_id: 1,
            uid: member.uid,
            status: 'registered',
            name: member.fullName,
            student_id: member.studentId,
            role: 'student',
            django_response: { event_id: 6202 },
          }]
          : []
        return jsonResponse({ events, next_cursor: events.length ? 1 : after, has_more: false })
      }
      if (requestUrl === '/api/access-logs/6202/photo/') return jsonResponse({ error: 'Photo service unavailable.' }, 503)
      throw new Error(`Unexpected Cabinet integration request: ${url}`)
    })
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    render(<App />)

    await waitFor(() => expect(document.querySelector('.app-root')?.getAttribute('data-motor-ready')).toBe('true'))
    await user.click(await screen.findByRole('button', { name: /close cabinet/i }))
    await user.click(await screen.findByRole('button', { name: /close station 2/i }))
    await user.click(await screen.findByRole('button', { name: 'CLOSE CABINET' }))
    await user.click(await screen.findByRole('button', { name: 'CLOSE STATION 2' }))

    expect(await screen.findByRole('heading', { name: 'Close Workflow Complete' })).toBeTruthy()
    expect(screen.getByText(/physical shutter movement was not verified/i)).toBeTruthy()
    expect(screen.getAllByText('Opened by')[0].parentElement.textContent).toContain('1')
    expect(screen.getAllByText('Closed by')[0].parentElement.textContent).toContain('1')
    expect(screen.getAllByText(member.fullName)).toHaveLength(2)
    expect(screen.getAllByText(member.studentId)).toHaveLength(2)
  })
})