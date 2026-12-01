import { useCallback, useEffect, useMemo, useState } from 'react'
import api from '../../services/api.js'
import PageHeader from '../../components/PageHeader'
import StatCard from '../../components/StatCard'
import DataTable from '../../components/DataTable'
import StatusBadge from '../../components/StatusBadge'
import AccessLogPhotoPanel from '../../components/accesslogs/AccessLogPhotoPanel.jsx'
import ViewInstructorAccessLogModal from '../../components/accesslogs/ViewInstructorAccessLogModal.jsx'
import SearchField from '../../components/SearchField.jsx'
import { CheckCircle2, AlertCircle, LogIn, Eye } from 'lucide-react'

const getStatusBadge = (status) => {
  if (!status) return <span className="text-[#6B7280]">—</span>
  const lower = String(status).toLowerCase()
  const label = lower.charAt(0).toUpperCase() + lower.slice(1)
  return <StatusBadge status={label} label={label} />
}

const formatDate = (value) => {
  if (!value) return 'Date unavailable'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Date unavailable'
    : new Intl.DateTimeFormat('en-US', {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone: 'Asia/Manila',
    }).format(date)
}

export default function StudentAccessLogs() {
  const [logs, setLogs] = useState([])
  const [loading, setLoading] = useState(true)
  const [stats, setStats] = useState({
    total_accesses_today: 0,
    successful_accesses_today: 0,
    failed_accesses_today: 0,
    active_students_today: 0,
  })
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [cabinetFilter, setCabinetFilter] = useState('')
  const [stationFilter, setStationFilter] = useState('all')
  const [accessTypeFilter, setAccessTypeFilter] = useState('all')
  const [dateFilter, setDateFilter] = useState('')
  const [page, setPage] = useState(1)
  const [pageCount, setPageCount] = useState(1)
  const [selectedLog, setSelectedLog] = useState(null)
  const [isViewModalOpen, setIsViewModalOpen] = useState(false)

  const fetchStats = useCallback(async () => {
    try {
      const response = await api.get('/access-logs/stats/')
      setStats((current) => response.data || current)
    } catch (err) {
      console.error('Failed to load access log stats:', err)
    }
  }, [])

  const fetchLogs = useCallback(async () => {
    setLoading(true)
    try {
      const params = { page, page_size: 10 }
      if (query.trim()) params.search = query.trim()
      if (statusFilter !== 'all') params.status = statusFilter
      if (cabinetFilter) params.cabinet_name = cabinetFilter
      if (stationFilter !== 'all') params.station = stationFilter
      if (accessTypeFilter !== 'all') params.access_type = accessTypeFilter
      if (dateFilter) { params.access_time_after = dateFilter; params.access_time_before = dateFilter }

      const response = await api.get('/access-logs/', { params })
      const data = response.data || {}
      const fetchedLogs = Array.isArray(data) ? data : data.results || []
      setLogs(fetchedLogs)
      if (typeof data.count === 'number') {
        setPageCount(Math.max(1, Math.ceil(data.count / 10)))
      }
    } catch (err) {
      console.error('Failed to load access logs:', err)
    } finally {
      setLoading(false)
    }
  }, [cabinetFilter, stationFilter, accessTypeFilter, dateFilter, page, query, statusFilter])

  useEffect(() => {
    const timeoutId = window.setTimeout(fetchStats, 0)
    return () => window.clearTimeout(timeoutId)
  }, [fetchStats])

  useEffect(() => {
    const timeoutId = window.setTimeout(fetchLogs, 0)
    return () => window.clearTimeout(timeoutId)
  }, [fetchLogs])

  const uniqueCabinets = useMemo(() => {
    return Array.from(new Set(logs.map((log) => log.cabinet_name).filter(Boolean))).sort()
  }, [logs])

  const handleViewDetails = (row) => {
    setSelectedLog(row)
    setIsViewModalOpen(true)
  }

  const columns = [
    {
      key: 'access_time',
      label: 'Date & Time',
      render: (value) => formatDate(value),
    },
    {
      key: 'station',
      label: 'Station',
      render: (value, row) => value || row.station || 'Not recorded',
    },
    {
      key: 'access_type',
      label: 'Access Type',
      render: (value, row) => value || row.access_type || 'Access Event',
    },
    {
      key: 'status',
      label: 'Status',
      render: (value) => getStatusBadge(value),
    },
    {
      key: 'photo_capture_status',
      label: 'Photo',
      render: (value, row) => <AccessLogPhotoPanel eventId={row.id} captureStatus={value} allowImage compact event={row} />,
    },
    {
      key: 'actions',
      label: 'Action',
      render: (_value, row) => (
        <button
          type="button"
          onClick={() => handleViewDetails(row)}
          className="inline-flex items-center gap-2 rounded-full bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700"
        >
          <Eye size={14} />
          View Details
        </button>
      ),
    },
  ]

  return (
    <div className="space-y-8">
      <PageHeader
        title="Access History"
        description="View your cabinet access activity and previous access results."
      />

      <div className="dashboard-stat-grid grid grid-cols-2 gap-2.5 max-[319px]:grid-cols-1 min-[1024px]:grid-cols-4 lg:gap-4">
        <StatCard icon={<LogIn size={18} />} label="Today’s Accesses" value={stats.total_accesses_today} subtitle="All attempts today" />
        <StatCard icon={<CheckCircle2 size={18} />} label="Successful Access" value={stats.successful_accesses_today} subtitle="Approved cabinet access" />
        <StatCard icon={<AlertCircle size={18} />} label="Failed Access" value={stats.failed_accesses_today} subtitle="Denied attempts" />
        <StatCard icon={<Eye size={18} />} label="Recent Records" value={logs.length} subtitle="Shown in the table below" />
      </div>

      <div className="rounded-[12px] border border-[#E5E7EB] bg-white p-6 shadow-sm">
        <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <h2 className="text-lg font-semibold text-[#111827]">Access History</h2>
            <p className="text-sm text-[#6B7280]">Search your records and open details for any cabinet activity.</p>
          </div>
          <div className="text-sm text-slate-500">{logs.length} records on this page · Page {page} of {pageCount}</div>
        </div>

        <div className="mb-6 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <SearchField value={query} onChange={(value) => { setPage(1); setQuery(value) }} onClear={() => { setPage(1); setQuery('') }} placeholder="Search access history..." ariaLabel="Search logs" />

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Status</label>
            <select
              value={statusFilter}
              onChange={(event) => {
                setPage(1)
                setStatusFilter(event.target.value)
              }}
              className="w-full rounded-lg border border-gray-200 bg-white px-3 py-3 text-sm outline-none focus:ring-1 focus:ring-blue-500"
            >
              <option value="all">All</option>
              <option value="success">Success</option>
              <option value="failed">Denied</option>
            </select>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Cabinet</label>
            <select value={cabinetFilter} onChange={(event) => { setPage(1); setCabinetFilter(event.target.value) }} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm outline-none transition-all focus:border-transparent focus:ring-2 focus:ring-blue-900">
              <option value="">All Cabinets</option>
              {uniqueCabinets.map((cabinet) => <option key={cabinet} value={cabinet}>{cabinet}</option>)}
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Station</label>
            <select value={stationFilter} onChange={(event) => { setPage(1); setStationFilter(event.target.value) }} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm outline-none focus:ring-2 focus:ring-blue-900">
              <option value="all">All Stations</option><option value="Station 1">Station 1</option><option value="Station 2">Station 2</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Access Type</label>
            <select value={accessTypeFilter} onChange={(event) => { setPage(1); setAccessTypeFilter(event.target.value) }} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm outline-none focus:ring-2 focus:ring-blue-900">
              <option value="all">All Access Types</option><option value="Cabinet Opened">Cabinet Opened</option><option value="Cabinet Closed">Cabinet Closed</option><option value="Cabinet Unlock">Cabinet Unlock</option><option value="Access Denied">Access Denied</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">Date</label>
            <input type="date" value={dateFilter} onChange={(event) => { setPage(1); setDateFilter(event.target.value) }} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm" />
          </div>
          {(query || statusFilter !== 'all' || cabinetFilter || stationFilter !== 'all' || accessTypeFilter !== 'all' || dateFilter) && <button type="button" onClick={() => { setQuery(''); setStatusFilter('all'); setCabinetFilter(''); setStationFilter('all'); setAccessTypeFilter('all'); setDateFilter(''); setPage(1) }} className="min-h-10 self-end rounded-lg border border-slate-200 px-3 text-sm font-semibold text-[#002B5B]">Reset Filters</button>}
        </div>

        <DataTable
          columns={columns}
          data={logs}
          loading={loading}
          emptyMessage="No cabinet access records yet"
          showActions={false}
          pagination={{
            current: page,
            total: pageCount,
            onPageChange: setPage,
          }}
        />
      </div>

      <ViewInstructorAccessLogModal
        isOpen={isViewModalOpen}
        log={selectedLog}
        allowPhotoPreview
        onClose={() => {
          setIsViewModalOpen(false)
          setSelectedLog(null)
        }}
      />
    </div>
  )
}
