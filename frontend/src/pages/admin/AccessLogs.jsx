import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../../services/api.js'
import PageHeader from '../../components/PageHeader'
import DataTable from '../../components/DataTable'
import StatusBadge from '../../components/StatusBadge'
import ViewAccessLogModal from '../../components/accesslogs/ViewAccessLogModal.jsx'
import AccessLogPhotoPanel from '../../components/accesslogs/AccessLogPhotoPanel.jsx'
import CabinetStationStatus from '../../components/CabinetStationStatus.jsx'
import DeleteAccessLogModal from '../../components/accesslogs/DeleteAccessLogModal.jsx'
import { formatAccessLogDuration } from '../../components/accesslogs/accessLogFormatters.js'
import SearchField from '../../components/SearchField.jsx'
import { pluralize } from '../../utils/labels.js'
import StatCard from '../../components/StatCard.jsx'
import ExpandedDetailsGrid from '../../components/ExpandedDetailsGrid.jsx'
import { Eye, Trash2, ShieldCheck, MoreHorizontal, Globe, KeyRound, Lock, LogOut, UserPlus, FileSpreadsheet, CheckCircle2, AlertCircle, CalendarDays, Users } from 'lucide-react'

const formatDate = (value) => {
  if (!value) return 'No date recorded'
  try {
    return new Intl.DateTimeFormat('en-US', {
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(new Date(value))
  } catch {
    return String(value)
  }
}

const normalizeText = (value) => (value || '').toString().toLowerCase()

export default function AccessLogs() {
  const navigate = useNavigate()
  const [logs, setLogs] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [roleFilter, setRoleFilter] = useState('all')
  const [accessTypeFilter, setAccessTypeFilter] = useState('all')
  const [dateFilter, setDateFilter] = useState('')
  const [sectionFilter, setSectionFilter] = useState('all')
  const [studentFilter, setStudentFilter] = useState('all')
  const [cabinetFilter, setCabinetFilter] = useState('all')
  const [stationFilter, setStationFilter] = useState('all')
  const [actionFilter, setActionFilter] = useState('all')
  const [photoFilter, setPhotoFilter] = useState('all')
  const [sortBy, setSortBy] = useState('newest')
  const [isViewModalOpen, setIsViewModalOpen] = useState(false)
  const [isDeleteModalOpen, setIsDeleteModalOpen] = useState(false)
  const [viewingLogId, setViewingLogId] = useState(null)
  const [selectedLog, setSelectedLog] = useState(null)
  const [deletingLog, setDeletingLog] = useState(null)
  const [toastMessage, setToastMessage] = useState('')
  const [selectedIds, setSelectedIds] = useState([])
  const [exporting, setExporting] = useState(false)
  const [openActionId, setOpenActionId] = useState(null)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [serverCount, setServerCount] = useState(0)
  const [advancedFiltersOpen, setAdvancedFiltersOpen] = useState(false)
  const fetchSequenceRef = useRef(0)
  const [dateRange, setDateRange] = useState('today')
  const [customStart, setCustomStart] = useState('')
  const [customEnd, setCustomEnd] = useState('')
  const [stats, setStats] = useState(null)
  const [loadedStatsKey, setLoadedStatsKey] = useState('')
  const statsRequestKey = `${dateRange}:${customStart}:${customEnd}`
  const customRangeIncomplete = dateRange === 'custom' && (!customStart || !customEnd)
  const statsLoading = !customRangeIncomplete && loadedStatsKey !== statsRequestKey
  const visibleStats = customRangeIncomplete ? null : stats
  const actionMenuRef = useRef(null)

  useEffect(() => {
    const handleClickOutside = (event) => {
      if (actionMenuRef.current && !actionMenuRef.current.contains(event.target)) {
        setOpenActionId(null)
      }
    }

    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      setPage(1)
      setSelectedIds([])
    }, 0)
    return () => window.clearTimeout(timeoutId)
  }, [query, statusFilter, roleFilter, accessTypeFilter, dateFilter, sectionFilter, studentFilter, cabinetFilter, stationFilter, actionFilter, photoFilter, sortBy, pageSize])

  const fetchLogs = useCallback(async () => {
    const sequence = ++fetchSequenceRef.current
    try {
      setLoading(true)
      const params = {
        page,
        page_size: pageSize,
        ordering: sortBy === 'oldest' ? 'access_time' : sortBy === 'name' ? 'user__last_name' : '-access_time',
      }
      if (query.trim()) params.search = query.trim()
      if (statusFilter !== 'all') params.status = statusFilter
      if (roleFilter !== 'all') params.role = roleFilter
      if (accessTypeFilter !== 'all') params.access_type = accessTypeFilter
      if (stationFilter !== 'all') params.station = stationFilter
      if (sectionFilter !== 'all') params.user__section = sectionFilter
      if (studentFilter !== 'all') params.student_id = studentFilter
      if (cabinetFilter !== 'all') params.cabinet_name = cabinetFilter
      if (actionFilter !== 'all') params.action = actionFilter
      if (photoFilter !== 'all') params.photo_capture_status = photoFilter
      if (dateFilter) {
        params.access_time_after = dateFilter
        params.access_time_before = dateFilter
      }
      const response = await api.get('/access-logs/', { params })
      const payload = response.data
      const rawLogs = Array.isArray(payload) ? payload : payload.results || []
      if (sequence !== fetchSequenceRef.current) return
      setLogs(rawLogs)
      setServerCount(Array.isArray(payload) ? rawLogs.length : Number(payload.count || rawLogs.length))
      setError('')
    } catch (err) {
      console.error('Error fetching logs:', err)
      setError('Failed to load access logs.')
    } finally {
      setLoading(false)
    }
  }, [page, pageSize, query, statusFilter, roleFilter, accessTypeFilter, stationFilter, sectionFilter, studentFilter, cabinetFilter, actionFilter, photoFilter, dateFilter, sortBy])

  useEffect(() => {
    const timeoutId = window.setTimeout(fetchLogs, 300)
    return () => window.clearTimeout(timeoutId)
  }, [fetchLogs])

  useEffect(() => {
    if (customRangeIncomplete) return
    let active = true
    api.get('/access-logs/stats/', { params: dateRange === 'custom' ? { range: 'custom', start: customStart, end: customEnd } : { range: dateRange } })
      .then((response) => {
        if (!active) return
        setStats(response.data)
      })
      .catch(() => {
        if (!active) return
        setStats(null)
      })
      .finally(() => {
        if (active) setLoadedStatsKey(statsRequestKey)
      })
    return () => { active = false }
  }, [dateRange, customStart, customEnd, statsRequestKey, customRangeIncomplete])

  const handleLogDeleted = async (deletedLogId) => {
    setLogs((existingLogs) => existingLogs.filter((log) => log.id !== deletedLogId))
    setToastMessage('Access log deleted successfully.')
    setIsDeleteModalOpen(false)
    setDeletingLog(null)
    setIsViewModalOpen(false)
    setViewingLogId(null)
    setSelectedLog(null)
    window.setTimeout(() => setToastMessage(''), 4000)

    try {
      await fetchLogs()
    } catch (err) {
      console.error('Failed to refresh logs after delete', err)
    }
  }

  const handleOpenViewModal = (id, row) => {
    if (!id) return
    setViewingLogId(id)
    setSelectedLog(row || null)
    setIsViewModalOpen(true)
  }

  const handleOpenDeleteModal = (row) => {
    setDeletingLog(row)
    setIsDeleteModalOpen(true)
  }

  const handleDeleteSelected = async () => {
    if (!selectedIds.length) return

    try {
      await Promise.all(selectedIds.map((id) => api.delete(`/access-logs/${id}/`)))
      setLogs((existingLogs) => existingLogs.filter((log) => !selectedIds.includes(log.id)))
      setSelectedIds([])
      setToastMessage('Selected access logs deleted successfully.')
      window.setTimeout(() => setToastMessage(''), 4000)
    } catch (err) {
      console.error('Error deleting selected access logs:', err)
      setToastMessage('Failed to delete selected access logs.')
      window.setTimeout(() => setToastMessage(''), 4000)
    }
  }

  const handleExportRecord = (row) => {
    const csvLines = [
      ['Field', 'Value'],
      ['Time', row.access_time || '—'],
      ['User', row.student_name || row.username || row.user_name || '—'],
      ['Role', row.role || row.user_role || '—'],
      ['Access Type', getAccessTypeLabel(row)],
      ['Station', row.station || '—'],
      ['Result', getResultLabel(row)],
      ['Duration', getDurationValue(row)],
    ]

    const csvContent = csvLines.map((line) => line.join(',')).join('\n')
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `access-log-${row.id || 'record'}.csv`
    link.click()
    URL.revokeObjectURL(url)
    setToastMessage('Access log exported successfully.')
    window.setTimeout(() => setToastMessage(''), 4000)
  }

  const handleExportExcel = async () => {
    const ids = selectedIds.length ? selectedIds : filteredLogs.map((log) => log.id)
    if (!ids.length || exporting) return
    setExporting(true)
    try {
      const response = await api.post('/access-logs/export-excel/', {
        ids,
        scope: selectedIds.length ? 'selected' : 'filtered',
      }, { responseType: 'blob' })
      const blob = response.data instanceof Blob
        ? response.data
        : new Blob([response.data], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = 'access-history-report.xlsx'
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 0)
      setToastMessage('Access history report exported successfully.')
    } catch (exportError) {
      if (exportError.response?.status === 401) {
        navigate('/admin/login')
        return
      }
      setToastMessage('Failed to export access logs.')
    } finally {
      setExporting(false)
      window.setTimeout(() => setToastMessage(''), 4000)
    }
  }

  const handleViewUserProfile = (row) => {
    const searchValue = row.student_name || row.username || row.user_name || row.email || ''
    navigate(`/admin/users?query=${encodeURIComponent(searchValue)}`)
    setToastMessage('Opened the Users page for this profile.')
    window.setTimeout(() => setToastMessage(''), 4000)
  }

  const roleOptions = useMemo(() => {
    const roles = Array.from(new Set(logs
      .map((log) => String(log.role || log.user_role || '').trim())
      .filter(Boolean)
      .map((value) => value.toLowerCase())))
      .sort()

    return [{ value: 'all', label: 'All roles' }, ...roles.map((role) => ({ value: role, label: role.charAt(0).toUpperCase() + role.slice(1) }))]
  }, [logs])

  const sectionOptions = useMemo(() => {
    const sections = Array.from(new Set(logs
      .map((log) => String(log.section_name || log.section || '').trim())
      .filter(Boolean)
      .map((value) => value.toLowerCase())))
      .sort()

    return [{ value: 'all', label: 'All sections' }, ...sections.map((section) => ({ value: section, label: section.charAt(0).toUpperCase() + section.slice(1) }))]
  }, [logs])

  const accessTypeOptions = useMemo(() => {
    const accessTypes = Array.from(new Set(logs.map((log) => log.access_type || 'Access Event')))
    return [{ value: 'all', label: 'All access types' }, ...accessTypes.map((type) => ({ value: type, label: type }))]
  }, [logs])

  const logOptions = useMemo(() => {
    const optionsFor = (getValue, getLabel) => {
      const unique = new Map()
      logs.forEach((log) => {
        const value = getValue(log)
        if (value !== null && value !== undefined && value !== '') {
          unique.set(String(value), getLabel(log))
        }
      })
      return [...unique.entries()].sort((left, right) => left[1].localeCompare(right[1]))
    }
    return {
      students: optionsFor((log) => log.user, (log) => `${log.student_name || log.username || 'Student'}${log.student_id ? ` (${log.student_id})` : ''}`),
      cabinets: optionsFor((log) => log.cabinet_name, (log) => log.cabinet_name),
      stations: optionsFor((log) => log.station, (log) => log.station),
      actions: optionsFor((log) => log.action, (log) => log.action),
    }
  }, [logs])

  const filteredLogs = useMemo(() => {
    let result = logs

    if (query.trim()) {
      const keyword = query.trim().toLowerCase()
      result = result.filter((log) =>
        [log.username, log.student_id, log.email, log.ip_address, log.student_name, log.section_name, log.cabinet_name, log.reason]
          .filter(Boolean)
          .some((value) => String(value).toLowerCase().includes(keyword)),
      )
    }

    if (statusFilter !== 'all') {
      result = result.filter((log) => resolveResult(log) === statusFilter.toLowerCase())
    }

    if (roleFilter !== 'all') {
      result = result.filter((log) => {
        const role = String(log.role || log.user_role || '').toLowerCase()
        return role === roleFilter.toLowerCase()
      })
    }

    if (accessTypeFilter !== 'all') {
      result = result.filter((log) => getAccessTypeLabel(log) === accessTypeFilter)
    }

    if (dateFilter) {
      result = result.filter((log) => {
        if (!log.access_time) return false
        const logDate = new Date(log.access_time)
        const selectedDate = new Date(dateFilter)
        return logDate.toDateString() === selectedDate.toDateString()
      })
    }

    if (sectionFilter !== 'all') {
      result = result.filter((log) => {
        const section = String(log.section_name || log.section || '').toLowerCase()
        return section === sectionFilter.toLowerCase()
      })
    }

    if (studentFilter !== 'all') result = result.filter((log) => String(log.user) === studentFilter)
    if (cabinetFilter !== 'all') result = result.filter((log) => log.cabinet_name === cabinetFilter)
    if (stationFilter !== 'all') result = result.filter((log) => log.station === stationFilter)
    if (actionFilter !== 'all') result = result.filter((log) => log.action === actionFilter)
    if (photoFilter !== 'all') {
      result = result.filter((log) => {
        const captureStatus = log.photo_capture_status || 'unavailable'
        return photoFilter === 'unavailable' ? captureStatus === 'unavailable' || captureStatus === 'failed' : captureStatus === photoFilter
      })
    }

    const sorted = [...result]
    sorted.sort((left, right) => {
      const leftTime = left.access_time ? new Date(left.access_time).getTime() : 0
      const rightTime = right.access_time ? new Date(right.access_time).getTime() : 0

      if (sortBy === 'oldest') return leftTime - rightTime
      if (sortBy === 'name') {
        const leftName = normalizeText(left.student_name || left.username || left.user_name || left.email)
        const rightName = normalizeText(right.student_name || right.username || right.user_name || right.email)
        return leftName.localeCompare(rightName)
      }
      return rightTime - leftTime
    })

    return sorted
  }, [logs, query, statusFilter, roleFilter, accessTypeFilter, dateFilter, sectionFilter, studentFilter, cabinetFilter, stationFilter, actionFilter, photoFilter, sortBy])

  function resolveResult(row) {
    const raw = String(row.status || '').toLowerCase()
    if (raw === 'success') return 'success'
    if (raw === 'in progress' || raw === 'in_progress' || raw === 'pending' || raw === 'processing') return 'in_progress'
    return raw ? 'failed' : 'in_progress'
  }

  const getResultBadge = (row) => {
    const result = resolveResult(row)
    const label = result === 'success' ? 'Success' : result === 'failed' ? 'Failed' : 'In Progress'
    return <StatusBadge status={label} label={label} />
  }

  const getResultLabel = (row) => {
    const result = resolveResult(row)
    return result === 'success' ? 'Success' : result === 'failed' ? 'Failed' : 'In Progress'
  }

  function getAccessTypeLabel(row) {
    return row.access_type || 'Access Event'
  }

  const getAccessTypeBadge = (row) => {
    const label = getAccessTypeLabel(row)
    const icons = {
      'Cabinet Unlock': KeyRound,
      'Cabinet Opened': Lock,
      'Cabinet Closed': LogOut,
      'NFC Registration': UserPlus,
      'Access Denied': ShieldCheck,
    }
    const Icon = icons[label] || Globe
    return <StatusBadge label={label} tone={label === 'Access Denied' ? 'danger' : 'info'} icon={Icon} />
  }

  const getDurationValue = (row) => {
    return formatAccessLogDuration(row.duration_seconds)
  }

  const totalPages = Math.max(1, Math.ceil(serverCount / pageSize))
  const nearbyPageNumbers = [...new Set([
    1,
    totalPages,
    page - 1,
    page,
    page + 1,
  ].filter((pageNumber) => pageNumber >= 1 && pageNumber <= totalPages))].sort((left, right) => left - right)
  const paginatedLogs = filteredLogs

  const toggleSelection = (id) => {
    setSelectedIds((current) => (current.includes(id) ? current.filter((entry) => entry !== id) : [...current, id]))
  }

  const activeFilterCount = [query, statusFilter, roleFilter, accessTypeFilter, dateFilter, sectionFilter, studentFilter, cabinetFilter, stationFilter, actionFilter, photoFilter]
    .filter((value) => value && value !== 'all').length

  const clearFilters = () => {
    setQuery('')
    setStatusFilter('all')
    setRoleFilter('all')
    setAccessTypeFilter('all')
    setDateFilter('')
    setSectionFilter('all')
    setStudentFilter('all')
    setCabinetFilter('all')
    setStationFilter('all')
    setActionFilter('all')
    setPhotoFilter('all')
    setSortBy('newest')
  }

  return (
    <div className="space-y-8">
      <PageHeader
        title="Access Logs Management"
        description="Monitor cabinet and NFC access events across all users."
      />

      <CabinetStationStatus detailLevel="admin" />

      <div className="flex flex-wrap justify-end gap-3">
        <label className="flex items-center gap-2 text-sm text-slate-600">
          Date range
          <select value={dateRange} onChange={(event) => setDateRange(event.target.value)} className="h-10 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-800">
            <option value="today">Today</option>
            <option value="yesterday">Yesterday</option>
            <option value="7d">Last 7 days</option>
            <option value="30d">Last 30 days</option>
            <option value="custom">Custom range</option>
          </select>
        </label>
        {dateRange === 'custom' && (
          <div className="flex items-center gap-2">
            <input type="date" aria-label="Start date" value={customStart} onChange={(event) => setCustomStart(event.target.value)} className="h-10 rounded-lg border border-slate-300 px-3 text-sm" />
            <input type="date" aria-label="End date" value={customEnd} onChange={(event) => setCustomEnd(event.target.value)} className="h-10 rounded-lg border border-slate-300 px-3 text-sm" />
          </div>
        )}
      </div>
      <section className="dashboard-stat-grid grid grid-cols-2 gap-2.5 max-[319px]:grid-cols-1 min-[1024px]:grid-cols-4 lg:gap-4" aria-label="Access log statistics">
        <StatCard icon={<CheckCircle2 />} label="Successful Access" value={statsLoading ? '—' : visibleStats?.successful_access ?? 0} subtitle="In the selected date range" bgColor="bg-emerald-50" textColor="text-emerald-700" />
        <StatCard icon={<AlertCircle />} label="Denied Access" value={statsLoading ? '—' : visibleStats?.denied_access ?? 0} subtitle="In the selected date range" bgColor="bg-rose-50" textColor="text-rose-700" />
        <StatCard icon={<CalendarDays />} label="Cabinet Sessions" value={statsLoading ? '—' : visibleStats?.cabinet_sessions ?? 0} subtitle="In the selected date range" bgColor="bg-blue-50" textColor="text-blue-800" />
        <StatCard icon={<Users />} label="Unique Users" value={statsLoading ? '—' : visibleStats?.unique_users ?? 0} subtitle="In the selected date range" bgColor="bg-amber-50" textColor="text-amber-700" />
      </section>

      {error && (
        <div className="rounded-[12px] border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 text-sm text-[#DC2626]">
          {error}
        </div>
      )}

      <div className="rounded-[12px] border border-[#E5E7EB] bg-white p-6 shadow-sm">
        <div className="mb-4 flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
          <div>
            <h2 className="text-lg font-semibold text-[#111827]">Access Log Directory</h2>
            <p className="text-sm text-[#6B7280]">Review access events, outcomes, and cabinet unlock activity.</p>
          </div>
        </div>

        <div className="mb-3 flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setAdvancedFiltersOpen((value) => !value)} aria-expanded={advancedFiltersOpen} className="min-h-10 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-taptrack-navy">
            Advanced Filters ({activeFilterCount})
          </button>
          {activeFilterCount > 0 && <button type="button" onClick={clearFilters} className="min-h-10 rounded-lg px-3 text-sm font-semibold text-red-700 hover:bg-red-50">Clear Filters</button>}
        </div>

        <div className="mb-4 flex flex-col gap-4 lg:flex-row lg:flex-wrap lg:items-center lg:justify-between">
          <SearchField value={query} onChange={setQuery} onClear={() => setQuery('')} placeholder="Search access logs..." ariaLabel="Search access logs" className="w-full lg:max-w-[360px]" />

          <div className="flex flex-1 flex-wrap gap-3 lg:justify-end">
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[150px] flex-1 lg:max-w-[180px]`}>
              <span className="sr-only">Filter role</span>
              <select value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                {roleOptions.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </label>
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[165px] flex-1 lg:max-w-[190px]`}>
              <span className="sr-only">Filter access type</span>
              <select value={accessTypeFilter} onChange={(e) => setAccessTypeFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                {accessTypeOptions.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </label>
            <label className="min-w-[150px] flex-1 lg:max-w-[160px]">
              <span className="sr-only">Filter result</span>
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="all">All results</option>
                <option value="success">Success</option>
                <option value="failed">Failed / Denied</option>
              </select>
            </label>
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[150px] flex-1 lg:max-w-[180px]`}>
              <span className="sr-only">Filter student</span>
              <select value={studentFilter} onChange={(e) => setStudentFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="all">All students</option>
                {logOptions.students.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
            </label>
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[150px] flex-1 lg:max-w-[180px]`}>
              <span className="sr-only">Filter Cabinet</span>
              <select value={cabinetFilter} onChange={(e) => setCabinetFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="all">All Cabinets</option>
                {logOptions.cabinets.map(([name, label]) => <option key={name} value={name}>{label}</option>)}
              </select>
            </label>
            <label className="min-w-[150px] flex-1 lg:max-w-[180px]">
              <span className="sr-only">Filter station</span>
              <select value={stationFilter} onChange={(e) => setStationFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="all">All stations</option>
                {logOptions.stations.map(([name, label]) => <option key={name} value={name}>{label}</option>)}
              </select>
            </label>
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[150px] flex-1 lg:max-w-[180px]`}>
              <span className="sr-only">Filter action</span>
              <select value={actionFilter} onChange={(e) => setActionFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="all">All actions</option>
                {logOptions.actions.map(([action, label]) => <option key={action} value={action}>{label}</option>)}
              </select>
            </label>
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[150px] flex-1 lg:max-w-[180px]`}>
              <span className="sr-only">Filter photo status</span>
              <select value={photoFilter} onChange={(e) => setPhotoFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="all">All photo statuses</option>
                <option value="pending">Pending</option>
                <option value="success">Captured</option>
                <option value="failed">Failed</option>
                <option value="unavailable">Unavailable / no record</option>
              </select>
            </label>
            <label className="min-w-[150px] flex-1 lg:max-w-[180px]">
              <span className="sr-only">Filter date</span>
              <input type="date" value={dateFilter} onChange={(e) => setDateFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50" />
            </label>
            <label className={`${advancedFiltersOpen ? '' : 'hidden '}min-w-[150px] flex-1 lg:max-w-[180px]`}>
              <span className="sr-only">Filter section</span>
              <select value={sectionFilter} onChange={(e) => setSectionFilter(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                {sectionOptions.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </label>
            <label className="min-w-[150px] flex-1 lg:max-w-[170px]">
              <span className="sr-only">Sort by</span>
              <select value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="h-11 w-full rounded-[10px] border border-[#D1D5DB] bg-white px-3 text-sm transition focus:border-taptrack-navy focus:ring-2 focus:ring-taptrack-gold/50">
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
                <option value="name">Name</option>
              </select>
            </label>
          </div>
        </div>

        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between text-sm text-slate-500">
          <div>
            {selectedIds.length > 0 && (
              <div className="flex items-center gap-3 rounded-full border border-[#E5E7EB] bg-[#F9FAFB] px-3 py-2">
                <span>{selectedIds.length} selected</span>
                <button type="button" onClick={handleDeleteSelected} className="font-semibold text-[#DC2626]">Delete selected</button>
                <button type="button" onClick={() => setSelectedIds([])} className="font-semibold text-[#374151]">Clear</button>
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <span>{pluralize(filteredLogs.length, 'result')}</span>
            <button type="button" onClick={handleExportExcel} disabled={!filteredLogs.length || exporting} className="inline-flex min-h-11 items-center gap-2 rounded-[8px] border border-[#D1D5DB] bg-white px-4 py-2 text-sm font-semibold text-taptrack-navy hover:bg-taptrack-gold/15 disabled:cursor-not-allowed disabled:opacity-50">
              <FileSpreadsheet size={16} />{exporting ? 'Exporting...' : `Export Excel${selectedIds.length ? ` (${selectedIds.length} selected)` : ''}`}
            </button>
          </div>
        </div>

        <DataTable
          columns={[
            { key: 'access_time', label: 'Date & Time', className: 'w-[14%]', render: (value) => formatDate(value) },
            { key: 'user', label: 'User', className: 'w-[15%]', render: (_value, row) => row.student_name || row.username || row.user_name || 'Unregistered card' },
            { key: 'role', label: 'Role', className: 'w-[8%]', render: (_value, row) => row.role || 'Role unavailable' },
            { key: 'station', label: 'Station', className: 'w-[10%]', render: (_value, row) => row.station || 'Station unavailable' },
            { key: 'access_type', label: 'Access Type', className: 'w-[17%]', render: (_value, row) => getAccessTypeBadge(row) },
            { key: 'status', label: 'Result', className: 'w-[10%]', render: (_value, row) => getResultBadge(row) },
            {
              key: 'photo_capture_status',
              label: 'Photo',
              className: 'w-[9%]',
              render: (value, row) => <AccessLogPhotoPanel eventId={row.id} captureStatus={value} allowImage compact event={row} />,
            },
            { key: 'duration_seconds', label: 'Duration', className: 'w-[8%]', render: (_value, row) => getDurationValue(row) },
            {
              key: 'actions',
              label: 'Action',
              className: 'w-[18%]',
              render: (_value, row) => (
                <div className="flex flex-wrap items-center gap-2">
                  <input type="checkbox" aria-label={`Select access log ${row.id}`} checked={selectedIds.includes(row.id)} onChange={() => toggleSelection(row.id)} className="h-4 w-4 rounded border-[#D1D5DB]" />
                  <div className="relative" ref={openActionId === row.id ? actionMenuRef : null}>
                    <button type="button" onClick={() => setOpenActionId((current) => (current === row.id ? null : row.id))} className="flex h-8 w-8 items-center justify-center rounded-md border border-[#D1D5DB] bg-white text-taptrack-navy transition hover:bg-taptrack-gold/20" aria-label="Open access log actions">
                      <MoreHorizontal size={16} />
                    </button>
                    {openActionId === row.id && (
                      <div className="absolute right-0 z-30 mt-2 w-48 rounded-[10px] border border-[#E5E7EB] bg-white p-2 shadow-lg">
                        <button type="button" onClick={() => { setOpenActionId(null); handleOpenViewModal(row.id, row) }} className="flex min-h-11 w-full items-center gap-2 rounded-[8px] px-3 py-2 text-sm text-[#111827] transition hover:bg-[#F3F4F6]"><Eye size={14} />View Details</button>
                        <button type="button" onClick={() => { setOpenActionId(null); handleViewUserProfile(row) }} className="flex min-h-11 w-full items-center gap-2 rounded-[8px] px-3 py-2 text-sm text-[#111827] transition hover:bg-[#F3F4F6]"><ShieldCheck size={14} />View User Profile</button>
                        <button type="button" onClick={() => { setOpenActionId(null); handleExportRecord(row) }} className="flex min-h-11 w-full items-center gap-2 rounded-[8px] px-3 py-2 text-sm text-[#111827] transition hover:bg-[#F3F4F6]"><Globe size={14} />Export Record</button>
                        <button type="button" onClick={() => { setOpenActionId(null); handleOpenDeleteModal(row) }} className="flex min-h-11 w-full items-center gap-2 rounded-[8px] px-3 py-2 text-sm text-[#DC2626] transition hover:bg-[#FEF2F2]"><Trash2 size={14} />Delete</button>
                      </div>
                    )}
                  </div>
                </div>
              ),
            },
          ]}
          data={paginatedLogs}
          loading={loading}
          showActions={false}
          expandable
          variant="monitoring"
          emptyMessage={logs.length ? 'No access logs match your filters.' : 'No access logs available.'}
          renderExpandedRow={(row) => (
            <ExpandedDetailsGrid
              items={[
                { label: 'Event ID', value: row.id },
                { label: 'User', value: row.student_name || row.username || row.user_name || 'Unregistered card' },
                { label: 'Station', value: row.station || 'Station unavailable' },
                { label: 'Access Method', value: row.access_method || 'Not recorded' },
                { label: 'Access Type', value: getAccessTypeLabel(row) },
                { label: 'Date and Time', value: formatDate(row.access_time) },
                { label: 'Session Duration', value: getDurationValue(row) },
                { label: 'Photo Status', value: row.photo_capture_status === 'success' ? 'Captured' : row.photo_capture_status === 'pending' ? 'Pending' : 'No photo available' },
              ]}
            />
          )}
        />

        <div className="mt-4 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-3 text-sm text-slate-600">
            <span>Showing {serverCount ? (page - 1) * pageSize + 1 : 0}–{Math.min(page * pageSize, serverCount)} of {serverCount}</span>
            <label className="flex items-center gap-2">Rows
              <select value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(1) }} className="h-9 rounded-md border border-slate-300 bg-white px-2">
                {[10, 25, 50, 100].map((size) => <option key={size} value={size}>{size}</option>)}
              </select>
            </label>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => setPage(1)} disabled={page === 1} className="min-h-10 rounded-md border border-slate-300 px-3 text-sm disabled:opacity-40">First</button>
            <button type="button" onClick={() => setPage((current) => Math.max(1, current - 1))} disabled={page === 1} className="min-h-10 rounded-md border border-slate-300 px-3 text-sm disabled:opacity-40">Previous</button>
            {nearbyPageNumbers.map((pageNumber, index) => (
              <span key={pageNumber} className="flex items-center gap-2">
                {index > 0 && pageNumber - nearbyPageNumbers[index - 1] > 1 && <span aria-label="More pages">…</span>}
                <button type="button" onClick={() => setPage(pageNumber)} aria-current={pageNumber === page ? 'page' : undefined} className={`h-10 min-w-10 rounded-md px-2 text-sm ${pageNumber === page ? 'bg-taptrack-gold font-semibold text-taptrack-navy' : 'border border-slate-300 text-slate-700'}`}>{pageNumber}</button>
              </span>
            ))}
            <button type="button" onClick={() => setPage((current) => Math.min(totalPages, current + 1))} disabled={page === totalPages} className="min-h-10 rounded-md border border-slate-300 px-3 text-sm disabled:opacity-40">Next</button>
            <button type="button" onClick={() => setPage(totalPages)} disabled={page === totalPages} className="min-h-10 rounded-md border border-slate-300 px-3 text-sm disabled:opacity-40">Last</button>
          </div>
        </div>
      </div>

      {toastMessage && (
        <div className="fixed bottom-4 right-4 rounded-lg bg-green-500 px-6 py-3 text-white shadow-lg">
          {toastMessage}
        </div>
      )}

      <ViewAccessLogModal
        isOpen={isViewModalOpen}
        logId={viewingLogId}
        log={selectedLog}
        onClose={() => {
          setIsViewModalOpen(false)
          setViewingLogId(null)
          setSelectedLog(null)
        }}
        onUnauthorized={() => {
          setIsViewModalOpen(false)
          setViewingLogId(null)
          setSelectedLog(null)
        }}
      />

      <DeleteAccessLogModal
        isOpen={isDeleteModalOpen}
        log={deletingLog}
        onClose={() => {
          setIsDeleteModalOpen(false)
          setDeletingLog(null)
        }}
        onUnauthorized={() => {
          setIsDeleteModalOpen(false)
          setDeletingLog(null)
        }}
        onDeleted={handleLogDeleted}
      />
    </div>
  )
}
