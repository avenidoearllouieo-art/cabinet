from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import AccessLog, CabinetEvent, CabinetSession, CabinetSessionAttendance, User
from .cabinet_reconciliation import RECOVERY_ACTION


@override_settings(TAPTRACK_CABINET_STATIONS=['Station 1', 'Station 2'])
class CabinetReconciliationTests(TestCase):
    url = '/api/cabinet-sessions/recovery/'

    def setUp(self):
        self.admin = User.objects.create_user(username='recovery-admin', email='recovery-admin@example.test', role='admin', administrator_id='90000109')
        self.student = User.objects.create_user(username='recovery-student', email='recovery-student@example.test', role='student', student_id='90000108')
        self.instructor = User.objects.create_user(username='recovery-instructor', email='recovery-instructor@example.test', role='instructor', instructor_id='90000110', nfc_uid='REC123')
        self.session = CabinetSession.objects.create(station='Station 1', session_initiator=self.student)
        self.session.opened_by.add(self.student)
        self.attendance = CabinetSessionAttendance.objects.create(session=self.session, user=self.student)
        self.log = AccessLog.objects.create(cabinet_session=self.session, user=self.student, station='Station 1')
        self.other = CabinetSession.objects.create(station='Station 2')
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def payload(self):
        return dict(session_id=self.session.pk, session_uuid=str(self.session.session_uuid),
                    updated_at=self.session.updated_at.isoformat(), reason='Inspected closed empty cabinet.',
                    confirmation=f'RECONCILE {self.session.pk}', isolated_and_kiosk_stopped=True,
                    physically_closed_and_secured=True, contents_retrieved_and_authorized=True)

    def assert_unchanged(self):
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, 'open')
        self.assertFalse(CabinetEvent.objects.exists())

    def test_preview_and_reconcile_preserve_history_and_other_station(self):
        preview = self.client.get(self.url)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(len(preview.data['sessions']), 2)
        self.assert_unchanged()
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.session.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.session.status, 'closed')
        self.assertEqual(self.other.status, 'open')
        self.assertIsNone(self.session.closed_at)
        self.assertEqual(self.session.session_initiator, self.student)
        self.assertTrue(self.session.opened_by.filter(pk=self.student.pk).exists())
        self.assertFalse(self.session.closed_by.exists())
        self.assertTrue(AccessLog.objects.filter(pk=self.log.pk).exists())
        self.attendance.refresh_from_db()
        self.assertIsNone(self.attendance.closed_attended_at)
        event = CabinetEvent.objects.get()
        self.assertEqual(event.user, self.admin)
        self.assertEqual(event.details['action'], RECOVERY_ACTION)
        self.assertFalse(event.details['motor_command_sent'])
        self.assertFalse(event.details['hardware_recovery_performed'])
        self.assertEqual(self.client.get(self.url).data['history'][0]['id'], event.pk)
        self.assertEqual(self.client.delete(f'/api/cabinet-events/{event.pk}/').status_code, 403)
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 409)
        self.assertEqual(CabinetEvent.objects.count(), 1)
        statuses = self.client.get('/api/cabinet-sessions/station-status/').data['stations']
        self.assertEqual([s['status'] for s in statuses], ['STATUS_UNKNOWN', 'OCCUPIED'])
        self.assertEqual([s['logical_status'] for s in statuses], ['AVAILABLE', 'OCCUPIED'])
        self.assertEqual([s['hardware_status'] for s in statuses], ['UNVERIFIED', 'UNVERIFIED'])

    def test_non_admin_and_anonymous_denied(self):
        for user in (self.student, self.instructor, None):
            self.client.force_authenticate(user=user)
            for response in (self.client.get(self.url), self.client.post(self.url, self.payload(), format='json')):
                self.assertIn(response.status_code, (401, 403))
        self.assert_unchanged()

    def test_all_attestations_and_exact_confirmation_required(self):
        for key, value in [('isolated_and_kiosk_stopped', False), ('physically_closed_and_secured', 'true'),
                           ('contents_retrieved_and_authorized', False), ('confirmation', 'wrong'), ('reason', '')]:
            with self.subTest(key=key):
                payload = self.payload()
                payload[key] = value
                self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 400)
        self.assert_unchanged()

    def test_stale_preview_and_wrong_identity_rejected(self):
        payload = self.payload()
        self.session.notes = 'Changed since review'
        self.session.save(update_fields=['notes', 'updated_at'])
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 409)
        payload = self.payload()
        payload['session_uuid'] = str(self.other.session_uuid)
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 409)
        self.assert_unchanged()

    def test_active_workflows_are_not_reconciled(self):
        for state in ('opening', 'closing'):
            self.session.workflow_state = state
            self.session.save(update_fields=['workflow_state', 'updated_at'])
            self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 409)
        self.assert_unchanged()

    def test_audit_failure_rolls_back_session_change(self):
        with patch('api.cabinet_reconciliation.CabinetEvent.objects.create', side_effect=RuntimeError('audit unavailable')):
            response = self.client.post(self.url, self.payload(), format='json')
            self.assertEqual(response.status_code, 500)
        self.assert_unchanged()
