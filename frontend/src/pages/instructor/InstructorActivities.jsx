import { useCallback, useEffect, useMemo, useState } from 'react'
import api from '../../services/api.js'
import PageHeader from '../../components/PageHeader'
import DataTable from '../../components/DataTable'
import ActionMenu from '../../components/ActionMenu'
import StatusBadge from '../../components/StatusBadge'
import AddActivityModal from '../../components/activities/AddActivityModal.jsx'
import EditActivityModal from '../../components/activities/EditActivityModal.jsx'
import ViewActivityModal from '../../components/activities/ViewActivityModal.jsx'
import DeleteActivityModal from '../../components/activities/DeleteActivityModal.jsx'
import SearchField from '../../components/SearchField.jsx'
import { pluralize } from '../../utils/labels.js'
import { Plus, ClipboardList, Edit2, Trash2, Eye, CheckCircle2, Clock3, Send } from 'lucide-react'
import StatCard from '../../components/StatCard.jsx'
import { useLocation } from 'react-router-dom'
import { fetchAllResults } from '../../services/paginatedResults.js'

const formatDate = (value) => {
  if (!value) return '—'
  try {
    return new Intl.DateTimeFormat('en-US', {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone: 'Asia/Manila',
    }).format(new Date(value))
  } catch {
    return String(value)
  }
}

export default function InstructorActivities() {
  const [activities, setActivities] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [isAddModalOpen, setIsAddModalOpen] = useState(false)
  const [isEditModalOpen, setIsEditModalOpen] = useState(false)
  const [isViewModalOpen, setIsViewModalOpen] = useState(false)
  const [isDeleteModalOpen, setIsDeleteModalOpen] = useState(false)
  const [editingActivityId, setEditingActivityId] = useState(null)
  const [selectedActivity, setSelectedActivity] = useState(null)
  const [deletingActivity, setDeletingActivity] = useState(null)
  const [toastMessage, setToastMessage] = useState('')
  const [sectionNamesById, setSectionNamesById] = useState({})
  const location = useLocation()
  const sectionId = new URLSearchParams(location.search).get('section')

  const fetchActivities = useCallback(async () => {
    try {
      setLoading(true)
      const [activityPage, sectionPage] = await Promise.all([
        fetchAllResults(api, '/activities/', sectionId ? { section: sectionId } : {}),
        fetchAllResults(api, '/sections/'),
      ])
      setActivities(activityPage.results)
      setSectionNamesById(Object.fromEntries(sectionPage.results.map((section) => [String(section.id), section.section_name])))
      setError('')
    } catch (err) {
      console.error('Error fetching activities:', err)
      setError('Failed to load activities.')
    } finally {
      setLoading(false)
    }
  }, [sectionId])

  useEffect(() => {
    const timeoutId = window.setTimeout(fetchActivities, 0)
    return () => window.clearTimeout(timeoutId)
  }, [fetchActivities])

  const handleActivitySaved = async (savedActivity) => {
    if (!savedActivity || !savedActivity.id) {
      await fetchActivities()
      return
    }

    if (editingActivityId) {
      setActivities((existing) =>
        existing.map((activity) => (activity.id === savedActivity.id ? savedActivity : activity))
      )
      setToastMessage('Activity updated successfully.')
    } else {
      setActivities((existing) => [savedActivity, ...existing])
      setToastMessage('Activity created successfully.')
    }

    setIsAddModalOpen(false)
    setIsEditModalOpen(false)
    setIsViewModalOpen(false)
    setEditingActivityId(null)
    setSelectedActivity(null)
    window.setTimeout(() => setToastMessage(''), 4000)
    await fetchActivities()
  }

  const handleActivityDeleted = async (deletedActivityId) => {
    setActivities((existing) => existing.filter((activity) => activity.id !== deletedActivityId))
    setToastMessage('Activity deleted successfully.')
    setIsDeleteModalOpen(false)
    setDeletingActivity(null)
    setIsEditModalOpen(false)
    setEditingActivityId(null)
    setSelectedActivity(null)
    await fetchActivities()
    window.setTimeout(() => setToastMessage(''), 4000)
  }

  const handleOpenEditModal = (id, row) => {
    if (!id) return
    setEditingActivityId(id)
    setSelectedActivity(row || null)
    setIsEditModalOpen(true)
  }

  const handleOpenDeleteModal = (row) => {
    setDeletingActivity(row)
    setIsDeleteModalOpen(true)
  }

  const handleOpenViewModal = (activity) => {
    setSelectedActivity(activity)
    setIsViewModalOpen(true)
  }

  const filteredActivities = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    if (!keyword) return activities
    return activities.filter((activity) =>
      [activity.title, activity.description]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(keyword))
    )
  }, [activities, query])

  const getAssignedSections = (activity) => {
    const assigned = Array.isArray(activity.assigned_sections) ? activity.assigned_sections : []
    const names = assigned.map((section) => {
      const id = typeof section === 'object' ? section.id ?? section.section_id : section
      return sectionNamesById[String(id)] || (typeof section === 'object' ? section.section_name : '')
    }).filter(Boolean)
    if (names.length) return names.join(', ')
    return activity.section_name || sectionNamesById[String(activity.section)] || 'No section assigned'
  }

  const totalActivities = activities.length
  const publishedActivities = activities.filter((activity) => ['active', 'published'].includes(String(activity.status || '').toLowerCase())).length
  const draftActivities = activities.filter((activity) => String(activity.status || '').toLowerCase() === 'draft').length
  const dueTodayActivities = activities.filter((activity) => {
    if (!activity.due_date) return false
    const due = new Date(activity.due_date)
    if (Number.isNaN(due.getTime())) return false
    const key = (date) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Manila', year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
    return key(due) === key(new Date())
  }).length

  const getDueStatus = (value) => {
    if (!value) return { label: 'No due date', tone: 'neutral' }
    const dueDate = new Date(value)
    if (Number.isNaN(dueDate.getTime())) return { label: 'Date unavailable', tone: 'neutral' }
    const now = new Date()
    if (dueDate < now) return { label: 'Overdue', tone: 'danger' }
    const manilaDate = (date) => new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Manila', year: 'numeric', month: '2-digit', day: '2-digit',
    }).format(date)
    if (manilaDate(dueDate) === manilaDate(now)) return { label: 'Due today', tone: 'warning' }
    return { label: 'Upcoming', tone: 'info' }
  }

  const columns = [
    { key: 'title', label: 'Activity', className: 'min-w-[190px]', render: (value) => value || 'Untitled activity' },
    { key: 'assigned_sections', label: 'Assigned Sections', className: 'min-w-[140px]', render: (_value, row) => getAssignedSections(row) },
    { key: 'created_at', label: 'Created', className: 'min-w-[115px]', render: (value) => formatDate(value) },
    { key: 'due_date', label: 'Due Date', className: 'min-w-[130px]', render: (value) => formatDate(value) },
    { key: 'due_status', label: 'Due Status', className: 'min-w-[105px]', render: (_value, row) => { const status = getDueStatus(row.due_date); return <StatusBadge label={status.label} tone={status.tone} /> } },
    {
      key: 'status',
      label: 'Status',
      className: 'min-w-[95px]',
      render: (value) => {
        const label = value ? String(value).replaceAll('_', ' ') : 'Unknown'
        return <StatusBadge status={label} label={label} />
      },
    },
    {
      key: 'actions',
      label: 'Action',
      className: 'min-w-[115px]',
      render: (_value, row) => (
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => handleOpenViewModal(row)}
            className="instructor-table-action"
            title="View activity"
          >
            <Eye size={14} />
            View
          </button>
          <ActionMenu
            label={`More actions for ${row.title}`}
            actions={[
              { label: 'Edit', icon: Edit2, onClick: () => handleOpenEditModal(row.id, row) },
              { label: 'Delete', icon: Trash2, onClick: () => handleOpenDeleteModal(row), danger: true },
            ]}
          />
        </div>
      ),
    },
  ]

  return (
    <div className="space-y-5">
      <PageHeader
        title="Activities"
        description="Create and manage your teaching activities"
        action={<button type="button" onClick={() => { setEditingActivityId(null); setSelectedActivity(null); setIsAddModalOpen(true) }} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-[#FFBE0B] px-4 py-2 font-semibold text-[#082B53] transition hover:bg-[#e0a800] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#082B53]"><Plus size={18} />Add Activity</button>}
      />

      <div className="dashboard-stat-grid grid grid-cols-2 gap-2.5 max-[319px]:grid-cols-1 min-[1024px]:grid-cols-4 lg:gap-4">
        <StatCard icon={<ClipboardList />} label="Total Activities" value={totalActivities} subtitle="Created by you" bgColor="bg-blue-50" textColor="text-blue-900" />
        <StatCard icon={<CheckCircle2 />} label="Published Activities" value={publishedActivities} subtitle="Currently available" bgColor="bg-emerald-50" textColor="text-emerald-900" />
        <StatCard icon={<Clock3 />} label="Draft Activities" value={draftActivities} subtitle="Not published" bgColor="bg-amber-50" textColor="text-amber-900" />
        <StatCard icon={<Send />} label="Activities Due Today" value={dueTodayActivities} subtitle="In the current Manila date" bgColor="bg-violet-50" textColor="text-violet-700" />
      </div>

      <div className="rounded-xl border border-[#E5E7EB] bg-white p-4 shadow-sm">
        <div className="mb-4 flex w-full flex-col items-center justify-between gap-3 rounded-lg border border-[#dbe5f0] bg-[#f7f9fc] p-3 md:flex-row">
          <SearchField value={query} onChange={setQuery} onClear={() => setQuery('')} placeholder="Search activities..." ariaLabel="Search activities" className="w-full md:max-w-md" />
          <span className="text-sm text-slate-500">{pluralize(filteredActivities.length, 'activity', 'activities')}</span>
        </div>

        {error && (
          <div className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {error}
          </div>
        )}

        {loading ? (
          <div className="p-8 text-center text-slate-500">Loading activities...</div>
        ) : filteredActivities.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[#E5E7EB] bg-[#F8FAFC] p-8 text-center">
            <div className="mb-3 flex justify-center text-4xl text-[#2563EB]">
              <ClipboardList size={32} />
            </div>
            <p className="text-[#6B7280]">
              {query ? 'No activities match your search.' : 'No activities created yet.'}
            </p>
          </div>
        ) : (
          <DataTable
            columns={columns}
            rows={filteredActivities}
            variant="instructor"
            expandable
            constrainTableHeight={false}
            renderExpandedRow={(row) => (
              <dl className="grid gap-3 text-sm sm:grid-cols-2">
                <div className="sm:col-span-2"><dt className="text-slate-500">Description</dt><dd className="mt-1 whitespace-pre-wrap font-medium text-slate-800">{row.description || 'No description provided'}</dd></div>
                <div><dt className="text-slate-500">Assigned sections</dt><dd className="mt-1 font-medium text-slate-800">{getAssignedSections(row)}</dd></div>
                <div><dt className="text-slate-500">Created date</dt><dd className="mt-1 font-medium text-slate-800">{formatDate(row.created_at)}</dd></div>
                <div><dt className="text-slate-500">Due date</dt><dd className="mt-1 font-medium text-slate-800">{formatDate(row.due_date)}</dd></div>
                <div><dt className="text-slate-500">Submission count</dt><dd className="mt-1 font-medium text-slate-800">{typeof row.submitted_students_count === 'number' ? row.submitted_students_count : 'Not recorded'}</dd></div>
              </dl>
            )}
          />
        )}
      </div>

      {toastMessage && (
        <div className="fixed bottom-6 right-6 rounded-lg bg-green-100 px-4 py-3 text-sm font-medium text-green-800 shadow-lg">
          {toastMessage}
        </div>
      )}

      <AddActivityModal
        isOpen={isAddModalOpen && !editingActivityId}
        onClose={() => {
          setIsAddModalOpen(false)
          setEditingActivityId(null)
          setSelectedActivity(null)
        }}
        onSaved={handleActivitySaved}
      />

      <EditActivityModal
        isOpen={isEditModalOpen && !!editingActivityId}
        activityId={editingActivityId}
        activity={selectedActivity}
        onClose={() => {
          setIsEditModalOpen(false)
          setEditingActivityId(null)
          setSelectedActivity(null)
        }}
        onSaved={handleActivitySaved}
      />

      <ViewActivityModal
        isOpen={isViewModalOpen}
        activityId={selectedActivity?.id}
        activity={selectedActivity}
        onClose={() => {
          setIsViewModalOpen(false)
          setSelectedActivity(null)
        }}
        onEdit={() => {
          setIsViewModalOpen(false)
          handleOpenEditModal(selectedActivity?.id, selectedActivity)
        }}
      />

      <DeleteActivityModal
        isOpen={isDeleteModalOpen}
        activity={deletingActivity}
        onClose={() => {
          setIsDeleteModalOpen(false)
          setDeletingActivity(null)
        }}
        onDeleted={handleActivityDeleted}
      />
    </div>
  )
}
