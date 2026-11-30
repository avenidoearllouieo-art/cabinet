"""Administrative reconciliation only; never invokes a device or motor workflow."""
from django.conf import settings
from django.db import transaction
from rest_framework import serializers

from .models import CabinetEvent, CabinetSession

RECOVERY_ACTION = 'closed_cabinet_session_reconciliation'


class ReconciliationConflict(ValueError):
    pass


def recovery_events():
    return CabinetEvent.objects.filter(
        event_type=CabinetEvent.EventTypeChoices.MAINTENANCE,
        details__action=RECOVERY_ACTION,
    )


def is_recovery_event(event):
    return (event.event_type == CabinetEvent.EventTypeChoices.MAINTENANCE
            and isinstance(event.details, dict)
            and event.details.get('action') == RECOVERY_ACTION)


def candidates():
    return CabinetSession.objects.filter(
        station__in=settings.TAPTRACK_CABINET_STATIONS,
        status=CabinetSession.StatusChoices.OPEN,
    ).order_by('station', 'pk')


def preview():
    return [{
        'id': s.pk, 'station': s.station, 'session_uuid': str(s.session_uuid),
        'updated_at': s.updated_at.isoformat(), 'opened_at': s.opened_at.isoformat(),
        'workflow_state': s.workflow_state,
        'participants': [u.get_full_name().strip() or u.username for u in s.opened_by.all()],
        'eligible': s.workflow_state == CabinetSession.WorkflowStateChoices.IDLE,
    } for s in candidates().prefetch_related('opened_by')]


class ReconciliationRequest(serializers.Serializer):
    session_id = serializers.IntegerField(min_value=1)
    session_uuid = serializers.UUIDField()
    updated_at = serializers.DateTimeField()
    reason = serializers.CharField(min_length=10, max_length=500)
    confirmation = serializers.CharField()
    isolated_and_kiosk_stopped = serializers.BooleanField()
    physically_closed_and_secured = serializers.BooleanField()
    contents_retrieved_and_authorized = serializers.BooleanField()

    def validate(self, attrs):
        # Require actual JSON booleans, not permissive string coercion.
        if set(self.initial_data) != set(self.fields):
            raise serializers.ValidationError('Supply exactly the required recovery fields.')
        for key in ('isolated_and_kiosk_stopped', 'physically_closed_and_secured',
                    'contents_retrieved_and_authorized'):
            if self.initial_data.get(key) is not True:
                raise serializers.ValidationError({key: 'Explicit on-site confirmation is required.'})
        if attrs['confirmation'] != f"RECONCILE {attrs['session_id']}":
            raise serializers.ValidationError({'confirmation': 'Confirmation does not match the selected session.'})
        return attrs


def reconcile(data, actor):
    with transaction.atomic():
        session = candidates().select_for_update().filter(pk=data['session_id']).first()
        if (session is None or session.session_uuid != data['session_uuid']
                or session.updated_at != data['updated_at']):
            raise ReconciliationConflict('Session changed. Refresh and inspect the current session before retrying.')
        if session.workflow_state != CabinetSession.WorkflowStateChoices.IDLE:
            raise ReconciliationConflict('Opening or closing workflow is still active. Do not reconcile until investigated.')
        # Administrative closure is not a successful motor movement or NFC attendance.
        # Preserve closed_at (normally null), identities, attendance, logs and notes.
        session.status = CabinetSession.StatusChoices.CLOSED
        session.save(update_fields=['status', 'updated_at'])
        event = CabinetEvent.objects.create(
            user=actor, event_type=CabinetEvent.EventTypeChoices.MAINTENANCE,
            details={
                'action': RECOVERY_ACTION, 'session_id': session.pk,
                'session_uuid': str(session.session_uuid), 'station': session.station,
                'actor_id': actor.pk, 'actor_username': actor.username,
                'reason': data['reason'], 'previous_status': 'open', 'new_status': 'closed',
                'door_state': 'closed and secured (operator attestation, not sensor verified)',
                'contents_retrieved_and_authorized': True,
                'isolated_and_kiosk_stopped': True,
                'motor_command_sent': False, 'hardware_recovery_performed': False,
                'attendance_changed': False,
            },
        )
        return event


def history_item(event):
    return {'id': event.pk, 'timestamp': event.timestamp.isoformat(), **event.details}
