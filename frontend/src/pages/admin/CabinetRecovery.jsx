import { useState, useRef } from 'react'
import api from '../../services/api.js'
import Modal from '../../components/Modal.jsx'

const checks = [
  ['isolated_and_kiosk_stopped', 'I am on site, motor power is isolated, the door is secured against falling, and the Cabinet Pi is shut down (no workflow or motor command can run).'],
  ['physically_closed_and_secured', 'I physically inspected this station and confirmed that the door is fully closed and secured.'],
  ['contents_retrieved_and_authorized', 'All belongings are retrieved, and I am authorized to end this session.'],
]

export default function CabinetRecovery({ onRecovered }) {
  const [visible, setVisible] = useState(false)
  const [tab, setTab] = useState('sessions')
  const [data, setData] = useState(null)
  const [selected, setSelected] = useState(null)
  const [confirmed, setConfirmed] = useState({})
  const [reason, setReason] = useState('')
  const [phrase, setPhrase] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const pending = useRef(false)
  const clearSelection = () => { setSelected(null); setConfirmed({}); setReason(''); setPhrase('') }
  const load = async () => {
    setVisible(true); setBusy(true); setError(''); setData(null); clearSelection()
    try { setData((await api.get('/cabinet-sessions/recovery/')).data) }
    catch { setError('Recovery information could not be loaded. No change was made.') }
    finally { setBusy(false) }
  }
  const submit = async (event) => {
    event.preventDefault()
    if (pending.current || !selected?.eligible || !checks.every(([key]) => confirmed[key] === true) || phrase !== `RECONCILE ${selected.id}` || reason.trim().length < 10) return
    pending.current = true; setBusy(true); setError(''); setMessage('')
    try {
      await api.post('/cabinet-sessions/recovery/', {
        session_id: selected.id, session_uuid: selected.session_uuid, updated_at: selected.updated_at,
        reason: reason.trim(), confirmation: phrase, ...confirmed,
      })
      setMessage('Session reconciled. No motor command was sent. Keep motor power isolated until hardware recovery is complete. Restart the Cabinet Pi to refresh its UI.')
      clearSelection()
      try { await load(); onRecovered?.() } catch { setError('Recovery succeeded, but refresh failed. Refresh the page before continuing.') }
    } catch (err) {
      setError(err.response?.data?.error || 'Recovery result could not be confirmed. Refresh and inspect history before retrying.')
      clearSelection(); setData(null)
    } finally { pending.current = false; setBusy(false) }
  }
  return (
    <>
      <button type="button" disabled={busy} onClick={load} className="tt-button tt-button-secondary whitespace-nowrap disabled:opacity-50">Cabinet Recovery</button>
      <Modal isOpen={visible} onClose={() => { setVisible(false); clearSelection() }} title="Cabinet Recovery" description="Reconcile only physically verified, idle cabinet sessions. Recovery never sends a motor command." drawer maxWidth="760px">
        <div className="max-h-[75vh] overflow-y-auto">
          {message && <p role="status" className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">{message}</p>}
          {error && <p role="alert" className="mb-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>}
          <div className="mb-4 inline-flex rounded-lg border border-slate-200 bg-white p-1" role="tablist">
            <button type="button" role="tab" aria-selected={tab === 'sessions'} onClick={() => setTab('sessions')} className={`min-h-9 rounded-md px-3 text-sm font-semibold ${tab === 'sessions' ? 'bg-taptrack-navy text-white' : 'text-slate-600'}`}>Active sessions</button>
            <button type="button" role="tab" aria-selected={tab === 'history'} onClick={() => setTab('history')} className={`min-h-9 rounded-md px-3 text-sm font-semibold ${tab === 'history' ? 'bg-taptrack-navy text-white' : 'text-slate-600'}`}>Recovery History</button>
          </div>
          {busy && <p className="py-6 text-center text-sm text-slate-500">Loading cabinet recovery records…</p>}
          {!busy && data && tab === 'sessions' && (
            <div className="space-y-3">
              <p className="text-sm text-slate-700">Physical position is not remotely verified. Shut down the Cabinet Pi and isolate motor power before confirming recovery.</p>
              {!data.sessions.length && <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 px-6 py-10 text-center"><p className="font-semibold text-slate-800">No active or unresolved sessions</p><p className="mt-1 text-sm text-slate-500">There are currently no sessions eligible for cabinet recovery.</p></div>}
              {data.sessions.map((session) => <div key={session.id} className="rounded-lg border border-slate-200 p-4">
                <div className="flex flex-wrap items-start justify-between gap-3"><div><p className="font-semibold text-slate-900">{session.station} · Session #{session.id}</p><p className="mt-1 text-sm text-slate-600">Initiator: {session.initiator || 'Not recorded'} · Status: {session.status || session.workflow_state}</p><p className="text-sm text-slate-600">Opened: {session.opened_at ? new Date(session.opened_at).toLocaleString() : 'Not recorded'} · Duration: {session.duration || 'Not recorded'}</p><p className="text-sm text-slate-600">Recovery eligibility: {session.eligible ? 'Eligible after confirmations' : 'Not eligible'}</p></div><button type="button" disabled={busy || !session.eligible} onClick={() => { clearSelection(); setSelected(session) }} className="min-h-10 rounded-md border border-slate-300 px-3 text-sm font-semibold text-taptrack-navy disabled:opacity-50">{session.eligible ? 'Recover session' : 'Investigate first'}</button></div>
              </div>)}
              {selected && <form onSubmit={submit} className="space-y-3 rounded-lg border border-slate-300 p-4">
                <h3 className="font-semibold">Confirm {selected.station} · Session #{selected.id}</h3>
                {checks.map(([key, label]) => <label key={key} className="flex items-start gap-2 text-sm"><input type="checkbox" required disabled={busy} checked={confirmed[key] === true} onChange={(event) => setConfirmed((previous) => ({ ...previous, [key]: event.target.checked }))} />{label}</label>)}
                <label className="block text-sm">Recovery reason<textarea required minLength={10} maxLength={500} disabled={busy} value={reason} onChange={(event) => setReason(event.target.value)} className="mt-1 block w-full rounded border p-2" /></label>
                <label className="block text-sm">Type RECONCILE {selected.id}<input required disabled={busy} value={phrase} onChange={(event) => setPhrase(event.target.value)} className="mt-1 block w-full rounded border p-2" /></label>
                <button type="submit" disabled={busy || !checks.every(([key]) => confirmed[key] === true) || phrase !== `RECONCILE ${selected.id}` || reason.trim().length < 10} className="rounded bg-taptrack-navy px-4 py-2 font-semibold text-white disabled:opacity-50">Reconcile without motor movement</button>
                <button type="button" disabled={busy} onClick={clearSelection} className="ml-3 rounded border px-3 py-2">Cancel</button>
              </form>}
            </div>
          )}
          {!busy && data && tab === 'history' && (
            <div className="space-y-2">
              {!data.history.length && <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 px-6 py-8 text-center text-sm text-slate-500">No recovery records.</div>}
              {data.history.map((record) => <article key={record.id} className="rounded-lg border border-slate-200 p-3 text-sm"><p className="font-semibold text-slate-900">{record.station} · Session #{record.session_id}</p><p className="text-slate-500">{new Date(record.timestamp).toLocaleString()} · {record.actor_username}</p><p className="mt-1 text-slate-700">{record.reason}</p><p className="text-xs text-slate-500">Operator-confirmed closure; no motor command or attendance change.</p></article>)}
            </div>
          )}
        </div>
      </Modal>
    </>
  )
}
