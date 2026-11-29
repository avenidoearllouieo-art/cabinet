import { describe, expect, it, vi } from 'vitest'
import {
  cancelPasswordRecovery,
  fetchCabinetWorkflow,
  fetchNfcServiceStatus,
  fetchPasswordRecoveryBridgeStatus,
  fetchPasswordRecoveryQueue,
  fetchPasswordRecoveryStatus,
  fetchScanEvents,
  sendCabinetWorkflow,
  sendMotorCommission,
  startPasswordRecovery,
} from './scanResultBridge.js'

const djangoPasswordResetStatusUrl = `${(import.meta.env.VITE_DJANGO_API_BASE_URL || '/api').replace(/\/$/, '')}/auth/password-reset/status/`

describe('Cabinet workflow status requests', () => {
  it('sends detached motor commissioning without session fields', async () => {
    let request
    const result = await sendMotorCommission('Station 1', 'OPEN', 'conservative', {
      fetcher: async (url, options) => {
        request = { url: String(url), options }
        return new Response(JSON.stringify({
          commission_only: true,
          station: 'Station 1',
          action: 'OPEN',
          profile: 'conservative',
          outcome: 'uncertain',
          transaction_id: 12,
          physical_movement_verified: false,
        }), { status: 200 })
      },
    })

    expect(request.url).toBe('http://localhost:3000/nfc-bridge/cabinet/motor-commission')
    expect(request.options.method).toBe('POST')
    expect(JSON.parse(request.options.body)).toEqual({
      station: 'Station 1', action: 'OPEN', profile: 'conservative',
    })
    expect(result.commission_only).toBe(true)
    expect(result.physical_movement_verified).toBe(false)
  })

  it('uses the real NFC bridge for workflow reads without mock headers', async () => {
    let request
    const result = await fetchCabinetWorkflow({
      fetcher: async (url, options) => {
        request = { url, options }
        return new Response(JSON.stringify({ mode: 'hardware', stations: [] }), { status: 200 })
      },
    })

    expect(request.url).toBe('http://localhost:3000/nfc-bridge/cabinet/workflow')
    expect(request.options.method).toBe('GET')
    expect(request.options.headers['X-TapTrack-Mock-Mode']).toBeUndefined()
    expect(request.options.body).toBeUndefined()
    expect(result.mode).toBe('hardware')
  })

  it('keeps hardware status reads on the bridge without a mock header', async () => {
    let request
    await fetchCabinetWorkflow({
      mode: 'hardware',
      fetcher: async (url, options) => {
        request = { url: String(url), options }
        return new Response(JSON.stringify({ mode: 'hardware', stations: [] }), { status: 200 })
      },
    })

    expect(request.url).toBe('http://localhost:3000/nfc-bridge/cabinet/workflow')
    expect(request.options.method).toBe('GET')
    expect(request.options.headers['X-TapTrack-Mock-Mode']).toBeUndefined()
    expect(request.options.body).toBeUndefined()
  })

  it('reports bridge network failures as retryable reader-unavailable errors', async () => {
    await expect(fetchScanEvents(0, {
      fetcher: async () => { throw new TypeError('Failed to fetch') },
    })).rejects.toThrow('NFC bridge unavailable. Check the NFC service connection.')
  })

  it('uses tail=1 only when establishing a fresh scan cursor', async () => {
    let requestUrl
    const batch = await fetchScanEvents(null, {
      fetcher: async (url) => {
        requestUrl = new URL(url)
        return new Response(JSON.stringify({ events: [], next_cursor: 75, has_more: false }), { status: 200 })
      },
    })

    expect(requestUrl.searchParams.get('tail')).toBe('1')
    expect(requestUrl.searchParams.has('after')).toBe(false)
    expect(requestUrl.searchParams.has('limit')).toBe(false)
    expect(batch).toEqual({ events: [], next_cursor: 75, has_more: false })
  })

  it('accepts an empty scan batch with a persisted safe-integer cursor', async () => {
    let requestUrl
    const batch = await fetchScanEvents(75, {
      fetcher: async (url) => {
        requestUrl = new URL(url)
        return new Response(JSON.stringify({
          events: [],
          next_cursor: 75,
          has_more: false,
        }), { status: 200 })
      },
    })

    expect(requestUrl.searchParams.get('after')).toBe('75')
    expect(requestUrl.searchParams.get('limit')).toBe('50')
    expect(batch).toEqual({ events: [], next_cursor: 75, has_more: false })
  })

  it('rejects invalid scan cursors before making a request', async () => {
    const fetcher = vi.fn()
    for (const cursor of [-1, 1.5, Number.MAX_SAFE_INTEGER + 1, undefined]) {
      await expect(fetchScanEvents(cursor, { fetcher })).rejects.toThrow('NFC scan cursor is invalid.')
    }
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('rejects negative or unsafe response cursors', async () => {
    for (const nextCursor of [-1, 1.5, Number.MAX_SAFE_INTEGER + 1, '75']) {
      await expect(fetchScanEvents(75, {
        fetcher: async () => new Response(JSON.stringify({
          events: [],
          next_cursor: nextCursor,
          has_more: false,
        }), { status: 200 }),
      })).rejects.toThrow('NFC scan bridge returned an invalid response.')
    }
  })

  it('identifies a missing hardware bridge for workflow status reads', async () => {
    await expect(fetchCabinetWorkflow({
      mode: 'hardware',
      fetcher: async () => { throw new TypeError('Failed to fetch') },
    })).rejects.toThrow('NFC bridge unavailable. Check the NFC service connection.')
  })

  it('reports failed backend workflow requests instead of returning simulated data', async () => {
    await expect(fetchCabinetWorkflow({
      fetcher: async () => { throw new TypeError('Failed to fetch') },
    })).rejects.toThrow('NFC bridge unavailable. Check the NFC service connection.')
  })

  it('rejects malformed station data before returning the workflow state', async () => {
    await expect(fetchCabinetWorkflow({
      fetcher: async () => new Response(JSON.stringify({
        mode: 'hardware',
        stations: [{ name: '', status: 'available', session: null }],
      }), { status: 200 }),
    })).rejects.toThrow('Cabinet workflow returned an invalid response.')
  })

  it('identifies a stale Pi bridge when the recovery queue route is missing', async () => {
    await expect(fetchPasswordRecoveryQueue({
      fetcher: async () => new Response(JSON.stringify({ error: 'Not found.' }), { status: 404 }),
    })).rejects.toThrow(/does not provide the password-recovery queue.*current nfc_service\.py.*port 5001/i)
  })

  it('loads masked recovery queue entries without exposing secrets', async () => {
    let request
    const queue = await fetchPasswordRecoveryQueue({
      fetcher: async (url, options) => {
        request = { url: String(url), options }
        return new Response(JSON.stringify({
          count: 1,
          results: [{
            request_id: 'opaque-request-id',
            display_name: 'Student A',
            account_reference: '•••-001',
            status: 'pending',
            reset_authorization: 'never-render-this',
            nfc_uid: 'never-render-this',
          }],
        }), { status: 200 })
      },
    })

    expect(request.url).toBe('http://localhost:3000/nfc-bridge/password-reset/queue')
    expect(request.options.method).toBe('GET')
    expect(queue).toHaveLength(1)
    expect(queue[0]).toEqual({
      request_id: 'opaque-request-id',
      display_name: 'Student A',
      account_reference: '•••-001',
      status: 'pending',
    })
    expect(queue[0]).not.toHaveProperty('reset_authorization')
    expect(queue[0]).not.toHaveProperty('nfc_uid')
  })

  it('reads the NFC bridge status endpoint without using the legacy mock service', async () => {
    let request
    const status = await fetchNfcServiceStatus({
      fetcher: async (url, options) => {
        request = { url: String(url), options }
        return new Response(JSON.stringify({ service: 'ready', reader_connected: true, state: 'waiting' }), { status: 200 })
      },
    })

    expect(request.url).toBe('http://localhost:3000/nfc-bridge/nfc/status')
    expect(request.options.method).toBe('GET')
    expect(status.reader_connected).toBe(true)
  })

  it('reports OPEN as unconfirmed when the proxy times out or the response is lost', async () => {
    const fetchers = [
      async () => new Response('', { status: 504 }),
      async () => new Response(JSON.stringify({ error: 'Request timed out' }), { status: 408 }),
      async () => new Response(JSON.stringify({ code: 'WORKFLOW_EXPIRED_BEFORE_DISPATCH' }), { status: 408 }),
      async () => { throw new TypeError('connection lost') },
      async () => { throw new DOMException('Request aborted', 'AbortError') },
    ]
    for (const fetcher of fetchers) {
      await expect(sendCabinetWorkflow('finish_open', {
        mode: 'hardware',
        station: 'Station 1',
        fetcher,
      })).rejects.toThrow('OPEN transmission and outcome are unconfirmed.')
    }
  })

  it('does not retry an uncertain OPEN workflow request automatically', async () => {
    const fetcher = vi.fn(async () => { throw new TypeError('connection lost') })

    await expect(sendCabinetWorkflow('finish_open', {
      mode: 'hardware',
      station: 'Station 1',
      fetcher,
    })).rejects.toThrow(/Inspect and reconcile before initiating another OPEN/i)

    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('reports confirmed pre-dispatch expiry when the bridge explicitly confirms no write', async () => {
    await expect(sendCabinetWorkflow('finish_open', {
      mode: 'hardware',
      station: 'Station 1',
      fetcher: async () => new Response(JSON.stringify({
        code: 'WORKFLOW_EXPIRED_BEFORE_DISPATCH',
        serial_command_sent: false,
        error: 'Cabinet workflow expired before dispatch. No motor command was sent.',
      }), { status: 408 }),
    })).rejects.toThrow('No motor command was sent.')
  })

  it('rejects malformed or non-final backend workflow success payloads', async () => {
    for (const payload of [
      { mode: 'hardware', station: 'Station 1', session: null },
      {
        mode: 'hardware',
        station: 'Station 1',
        session: { id: 3, station: 'Station 1', status: 'open', workflow_state: 'opening' },
      },
    ]) {
      await expect(sendCabinetWorkflow('finish_open', {
        mode: 'hardware',
        station: 'Station 1',
        fetcher: async () => new Response(JSON.stringify(payload), { status: 200 }),
      })).rejects.toThrow(/invalid session response|did not confirm/i)
    }
  })

  it('starts and cancels opaque password recovery requests through the loopback bridge', async () => {
    const calls = []
    const fetcher = async (url, options) => {
      calls.push({ url: String(url), options })
      return new Response(JSON.stringify(
        options.method === 'POST' && String(url).endsWith('/handoff')
          ? {
            request_id: 'opaque-id',
            state: 'waiting',
            message: 'Tap the registered card.',
            expires_at: '2026-10-24T12:00:00Z',
          }
          : { cancelled: true },
      ), { status: 200 })
    }

    await startPasswordRecovery('opaque-id', { fetcher })
    await cancelPasswordRecovery('opaque-id', { fetcher })

    expect(calls[0].url).toBe('http://localhost:3000/nfc-bridge/password-reset/handoff')
    expect(JSON.parse(calls[0].options.body)).toEqual({ request_id: 'opaque-id' })
    expect(calls[1].url).toBe('http://localhost:3000/nfc-bridge/password-reset/cancel')
    expect(JSON.parse(calls[1].options.body)).toEqual({ request_id: 'opaque-id' })
    await expect(startPasswordRecovery('')).rejects.toThrow('Enter a valid password-reset request ID.')
  })

  it('identifies an unrecognized Pi handoff route without masking unavailable request IDs', async () => {
    await expect(startPasswordRecovery('opaque-id', {
      fetcher: async () => new Response(JSON.stringify({ error: 'Not found.' }), { status: 404 }),
    })).rejects.toThrow(/Pi NFC service does not recognize the password-recovery handoff route/i)

    await expect(startPasswordRecovery('opaque-id', {
      fetcher: async () => new Response(JSON.stringify({
        error: 'This recovery request is unavailable on the configured Django server.',
      }), { status: 404 }),
    })).rejects.toThrow(/recovery request is unavailable on the configured Django server/i)
  })

  it('polls Django recovery status separately and rejects malformed responses', async () => {
    const requests = []
    const status = await fetchPasswordRecoveryStatus('opaque-id', {
      fetcher: async (url, options) => {
        requests.push({ url: String(url), options })
        return new Response(JSON.stringify({
          request_id: 'opaque-id',
          status: 'verified',
          reset_authorization: 'never-render-this-authorization',
        }), { status: 200 })
      },
    })
    expect(requests[0].url).toBe(djangoPasswordResetStatusUrl)
    expect(requests[0].options.credentials).toBe('same-origin')
    expect(JSON.parse(requests[0].options.body)).toEqual({ request_id: 'opaque-id' })
    expect(status.status).toBe('verified')

    await expect(fetchPasswordRecoveryStatus('opaque-id', {
      fetcher: async () => new Response(JSON.stringify({
        request_id: 'opaque-id',
        status: 'verified',
      }), { status: 200 }),
    })).rejects.toThrow('Password-reset status returned an invalid verification response.')

    await expect(fetchPasswordRecoveryStatus('opaque-id', {
      fetcher: async () => new Response('not-json', { status: 200 }),
    })).rejects.toThrow('Password-reset status returned malformed JSON.')
    await expect(fetchPasswordRecoveryBridgeStatus('opaque-id', {
      fetcher: async () => new Response(JSON.stringify({ request_id: 'different', state: 'waiting', message: 'wait' }), { status: 200 }),
    })).rejects.toThrow('Password-recovery bridge returned an invalid status response.')
  })
})