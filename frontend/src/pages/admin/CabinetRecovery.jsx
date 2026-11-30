import { useState, useRef } from 'react'
import api from '../../services/api.js'

const checks = [
  ['isolated_and_kiosk_stopped', 'I am on site, motor power is isolated, the door is secured against falling, and the Cabinet Pi is shut down (no workflow or motor command can run).'],
  ['physically_closed_and_secured', 'I physically inspected this station and confirmed that the door is fully closed and secured.'],
  ['contents_retrieved_and_authorized', 'All belongings are retrieved, and I am authorized to end this session.'],
]

export default function CabinetRecovery({ onRecovered }) {
  const [visible, setVisible] = useState(false)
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
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm" aria-label="Cabinet recovery">
      <h2 className="text-lg font-semibold text-taptrack-navy">Cabinet Recovery</h2>
      <p className="text-sm text-slate-600">Reconcile a stale session for a physically closed, empty cabinet. This does not move the door or clear motor safety faults.</p>
      <button type="button" disabled={busy} onClick={load} className="rounded-md border border-slate-300 px-4 py-2 font-semibold disabled:opacity-50">{visible ? 'Refresh recovery records' : 'Review cabinet recovery'}</button>
      {message && <p role="status" className="text-sm text-emerald-800">{message}</p>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {data && <>
        <p className="text-sm text-slate-700">Physical position is not remotely verified. Shut down the Cabinet Pi and isolate motor power before confirming any recovery.</p>
        {!data.sessions.length && <p>No active sessions.</p>}
        {data.sessions.map((session) => <div key={session.id} className="rounded-lg border border-slate-200 p-3">
          <p className="font-semibold">{session.station} · Session #{session.id}</p>
          <p className="text-sm">Workflow: {session.workflow_state} · Participants: {session.participants.join(', ') || 'None recorded'}</p>
          <button type="button" disabled={busy || !session.eligible} onClick={() => { clearSelection(); setSelected(session) }} className="mt-2 rounded-md border px-3 py-2 text-sm disabled:opacity-50">{session.eligible ? `Recover session #${session.id}` : 'Active workflow — investigate first'}</button>
        </div>)}
        {selected && <form onSubmit={submit} className="space-y-3 rounded-lg border border-slate-300 p-4">
          <h3 className="font-semibold">Confirm {selected.station} · Session #{selected.id}</h3>
          {checks.map(([key, label]) => <label key={key} className="flex items-start gap-2 text-sm"><input type="checkbox" required disabled={busy} checked={confirmed[key] === true} onChange={(event) => setConfirmed((previous) => ({ ...previous, [key]: event.target.checked }))} />{label}</label>)}
          <label className="block text-sm">Reason<textarea required minLength={10} maxLength={500} disabled={busy} value={reason} onChange={(event) => setReason(event.target.value)} className="mt-1 block w-full rounded border p-2" /></label>
          <label className="block text-sm">Type RECONCILE {selected.id}<input required disabled={busy} value={phrase} onChange={(event) => setPhrase(event.target.value)} className="mt-1 block w-full rounded border p-2" /></label>
          <button type="submit" disabled={busy || !checks.every(([key]) => confirmed[key] === true) || phrase !== `RECONCILE ${selected.id}` || reason.trim().length < 10} className="rounded bg-taptrack-navy px-4 py-2 font-semibold text-white disabled:opacity-50">Reconcile without motor movement</button>
          <button type="button" disabled={busy} onClick={clearSelection} className="ml-3 rounded border px-3 py-2">Cancel</button>
        </form>}
        <h3 className="font-semibold">Recovery history (latest 50)</h3>
        {!data.history.length && <p className="text-sm">No recovery records.</p>}
        {data.history.map((record) => <article key={record.id} className="rounded border p-3 text-sm">
          <p className="font-semibold">{record.station} · Session #{record.session_id}</p>
          <p>{new Date(record.timestamp).toLocaleString()} · {record.actor_username}</p>
          <p>{record.reason}</p><p>Operator-confirmed closure; no motor command or attendance change.</p>
        </article>)}
      </>}
    </section>
  )
}
