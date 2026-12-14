import json
import tempfile
import threading
import unittest
from pathlib import Path
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from motor_controller import (
    MAX_FRAME_BYTES,
    MotorOutcome,
    SerialMotorController,
)


SESSION = '0123456789abcdef'
NEW_SESSION = 'fedcba9876543210'


def response(session, transaction, status, command, reason=None):
    fields = ['RSP', '2', session, str(transaction), status, command]
    if reason is not None:
        fields.append(reason)
    return (','.join(fields) + '\n').encode('ascii')


class FakeSerial:
    def __init__(
        self,
        *,
        session_ids=None,
        command_responses=None,
        handshake_override=None,
        write_error=None,
        block_command_read=False,
        bench_mode='open_only',
    ):
        self.session_ids = deque(session_ids or [SESSION])
        self.last_transaction_id = 0
        self.motor_state = 'IDLE'
        self.command_responses = command_responses
        self.handshake_override = handshake_override
        self.write_error = write_error
        self.block_command_read = block_command_read
        self.command_started = False
        self.blocked_once = False
        self.read_started = threading.Event()
        self.release_read = threading.Event()

        self.responses = deque()
        self.writes = []
        self.timeout = None
        self.write_timeout = None
        self.port = None
        self.dtr = None
        self.rts = None
        self.opened = False
        self.closed = False
        self.stop_latched = False
        self.open_inputs = [False, False]
        self.close_inputs = [False, False]
        self.limit_abort_latched = False
        self.bench_mode = bench_mode
        self.status_override = None

    @property
    def is_open(self):
        return not self.closed

    @property
    def in_waiting(self):
        return sum(len(item) for item in self.responses if isinstance(item, bytes))

    def open(self):
        self.opened = True

    def write(self, payload):
        self.writes.append(payload)
        if self.write_error:
            raise self.write_error
        if payload.startswith(b'HELLO,2,'):
            nonce = payload[:-1].decode('ascii').split(',')[2]
            if self.handshake_override is not None:
                self.responses.append(self.handshake_override)
            else:
                session_id = self.session_ids[0] if len(self.session_ids) == 1 else self.session_ids.popleft()
                self.responses.append(
                    f'READY,2,{session_id},{nonce},{self.last_transaction_id},{self.motor_state}\n'.encode('ascii')
                )
        elif payload.startswith(b'STATUS,2,'):
            nonce = payload[:-1].decode('ascii').split(',')[2]
            if self.bench_mode in ('station2_relay', 'station2_relay_motion'):
                status = (
                    f'STATE,2,{self.session_ids[0]},{nonce},{self.last_transaction_id},{self.motor_state},'
                    f'{int(self.stop_latched)},{int(self.open_inputs[1])},{int(self.close_inputs[1])},'
                    f'{int(self.limit_abort_latched)},'
                    f'{"RELAY_S2_DIAG_V1" if self.bench_mode == "station2_relay" else "RELAY_S2_MOTION_V1"}\n'
                )
            elif self.bench_mode == 'four_limits':
                status = (
                    f'STATE,2,{self.session_ids[0]},{nonce},{self.last_transaction_id},{self.motor_state},'
                    f'{int(self.stop_latched)},{int(self.open_inputs[0])},{int(self.open_inputs[1])},'
                    f'{int(self.close_inputs[0])},{int(self.close_inputs[1])},'
                    f'{int(self.limit_abort_latched)},BENCH_NC_ENDPOINT\n'
                )
            elif self.bench_mode == 'bidirectional':
                status = (
                    f'STATE,2,{self.session_ids[0]},{nonce},{self.last_transaction_id},{self.motor_state},'
                    f'{int(self.stop_latched)},{int(self.open_inputs[0])},{int(self.open_inputs[1])},'
                    'BENCH_BIDIRECTIONAL\n'
                )
            else:
                status = (
                    f'STATE,2,{self.session_ids[0]},{nonce},{self.last_transaction_id},{self.motor_state},'
                    f'{int(self.stop_latched)},{int(self.open_inputs[0])},{int(self.open_inputs[1])},BENCH_OPEN_ONLY\n'
                )
            self.responses.append(self.status_override if self.status_override is not None else status.encode('ascii'))
        elif payload.startswith(b'ARM,2,'):
            fields = payload[:-1].decode('ascii').split(',')
            _, _, session_id, nonce = fields
            self.responses.append(f'ARMED,2,{session_id},{nonce}\n'.encode('ascii'))
        elif payload.startswith(b'DISARM,2,'):
            fields = payload[:-1].decode('ascii').split(',')
            _, _, session_id, nonce = fields
            self.responses.append(f'DISARMED,2,{session_id},{nonce}\n'.encode('ascii'))
        elif payload.startswith(b'SPEED,2,'):
            fields = payload[:-1].decode('ascii').split(',')
            _, _, session_id, profile = fields
            self.responses.append(f'SPEED_ACK,2,{session_id},{profile}\n'.encode('ascii'))
        elif payload.startswith(b'CMD,2,'):
            self.command_started = True
            fields = payload[:-1].decode('ascii').split(',')
            _, _, session_id, transaction_id, command = fields
            self.last_transaction_id = max(self.last_transaction_id, int(transaction_id))
            if self.command_responses is None:
                statuses = ('ACCEPTED', 'BUSY', 'DONE')
                for status in statuses:
                    self.responses.append(response(session_id, transaction_id, status, command))
            else:
                for item in self.command_responses:
                    self.responses.append(item)
                    if isinstance(item, bytes) and b',ABORTED,' in item and b',TARGET_LIMIT_OPEN\n' in item:
                        if self.bench_mode == 'four_limits':
                            endpoint_command = item.rstrip(b'\n').decode('ascii').split(',')[5]
                            endpoint_inputs = self.open_inputs if endpoint_command in ('1', '3') else self.close_inputs
                            endpoint_inputs[0 if endpoint_command in ('1', '2') else 1] = True
        return len(payload)

    def flush(self):
        pass

    def read_until(self, expected=b'\n', size=None):
        if self.block_command_read and self.command_started and not self.blocked_once:
            self.read_started.set()
            self.blocked_once = True
            self.release_read.wait(timeout=2)
        if not self.responses:
            return b''
        item = self.responses.popleft()
        if isinstance(item, Exception):
            raise item
        if size is not None and len(item) > size:
            self.responses.appendleft(item[size:])
            return item[:size]
        return item

    def close(self):
        self.closed = True


class SerialFactory:
    def __init__(self, serial_ports):
        self.serial_ports = deque(serial_ports)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return self.serial_ports.popleft()


class SerialMotorControllerTests(unittest.TestCase):
    def arm_for_bench_test(self, controller):
        self.assertTrue(controller.recover(
            operator_confirmed_driver_power_isolated=True,
            operator_confirmed_stationary=True,
            operator_confirmed_esp32_power_cycled=True,
        ))

    def test_mapping_and_correlated_v2_response_sequence(self):
        cases = (
            ('Station 1', 'OPEN', '1'),
            ('Station 2', 'OPEN', '3'),
        )
        for station, action, command in cases:
            with self.subTest(station=station, action=action):
                serial_port = FakeSerial()
                controller = SerialMotorController(serial_instance=serial_port)
                self.arm_for_bench_test(controller)

                result = controller.command(station, action)

                self.assertEqual(result.outcome, MotorOutcome.COMPLETED)
                self.assertTrue(result.command_transmitted)
                self.assertTrue(result.accepted)
                self.assertTrue(result.busy)
                self.assertEqual(result.session_id, SESSION)
                self.assertEqual(result.transaction_id, 1)
                self.assertEqual(serial_port.writes[0].split(b',')[0], b'HELLO')
                last_command = next((line for line in reversed(serial_port.writes) if line.startswith(b'CMD,')), None)
                self.assertEqual(last_command, f'CMD,2,{SESSION},1,{command}\n'.encode())
                self.assertEqual([line.split(',')[4] for line in result.responses], ['ACCEPTED', 'BUSY', 'DONE'])

    def test_station2_relay_motion_recovery_status_and_command_mapping(self):
        relay_environment = {
            'TAPTRACK_MOTOR_BENCH_MODE': 'station2_relay_motion',
            'TAPTRACK_MOTOR_ACTUATION_ENABLED': 'true',
            'TAPTRACK_MOTOR_LIMIT_SWITCHES_INSTALLED': 'true',
            'TAPTRACK_MOTOR_ESTOP_INSTALLED': 'true',
            'TAPTRACK_MOTOR_RECOVERY_PROCEDURE_APPROVED': 'true',
            'TAPTRACK_MOTOR_INDEPENDENT_STOP_VERIFIED': 'true',
            'TAPTRACK_MOTOR_RELAY_CONFIGURATION_VERIFIED': 'true',
            'TAPTRACK_CABINET_WORKFLOW_INGRESS_VERIFIED': 'true',
        }
        serial_port = FakeSerial(bench_mode='station2_relay_motion')
        with patch.dict('os.environ', relay_environment):
            controller = SerialMotorController(serial_instance=serial_port)
            self.arm_for_bench_test(controller)

            snapshot = controller.status_snapshot()
            self.assertEqual(snapshot['active_stations'], ['Station 2'])
            self.assertEqual(snapshot['open_inputs'], {'Station 2': False})
            self.assertEqual(snapshot['close_inputs'], {'Station 2': False})
            self.assertTrue(snapshot['close_available'])
            self.assertTrue(controller.armed)

            station1 = controller.command('Station 1', 'OPEN')
            self.assertEqual(station1.outcome, MotorOutcome.REJECTED)
            self.assertFalse(station1.command_transmitted)

            for transaction_id, (action, command) in enumerate(
                (('OPEN', '3'), ('CLOSE', '4')), start=1,
            ):
                result = controller.command('Station 2', action)
                self.assertEqual(result.outcome, MotorOutcome.COMPLETED)
                self.assertEqual(result.transaction_id, transaction_id)
                last_command = next(
                    line for line in reversed(serial_port.writes) if line.startswith(b'CMD,')
                )
                self.assertEqual(
                    last_command,
                    f'CMD,2,{SESSION},{transaction_id},{command}\n'.encode('ascii'),
                )

    def four_limit_controller(self, serial_port):
        with patch.dict('os.environ', {'TAPTRACK_MOTOR_BENCH_MODE': 'four_limits'}):
            return SerialMotorController(serial_instance=serial_port)

    def test_commissioned_four_limit_status_and_bidirectional_command_mapping(self):
        cases = (
            ('Station 1', 'OPEN', '1'),
            ('Station 1', 'CLOSE', '2'),
            ('Station 2', 'OPEN', '3'),
            ('Station 2', 'CLOSE', '4'),
        )
        serial_port = FakeSerial(bench_mode='four_limits')
        controller = self.four_limit_controller(serial_port)
        self.arm_for_bench_test(controller)

        self.assertEqual(controller.status_snapshot()['bench_mode'], 'four_limits')
        self.assertEqual(controller.status_snapshot()['close_inputs'], {
            'Station 1': False,
            'Station 2': False,
        })
        for transaction_id, (station, action, command) in enumerate(cases, start=1):
            with self.subTest(station=station, action=action):
                result = controller.command(station, action)
                self.assertEqual(result.outcome, MotorOutcome.COMPLETED)
                self.assertEqual(result.transaction_id, transaction_id)
                last_command = next((line for line in reversed(serial_port.writes) if line.startswith(b'CMD,')), None)
                self.assertEqual(last_command,
                                 f'CMD,2,{SESSION},{transaction_id},{command}\n'.encode('ascii'))

    def test_conservative_medium_and_fast_speed_profiles_are_acknowledged(self):
        for profile in ('conservative', 'medium', 'fast'):
            with self.subTest(profile=profile):
                serial_port = FakeSerial(bench_mode='four_limits')
                with patch.dict('os.environ', {
                    'TAPTRACK_MOTOR_BENCH_MODE': 'four_limits',
                    'TAPTRACK_MOTOR_SPEED_PROFILE': profile,
                }):
                    controller = SerialMotorController(serial_instance=serial_port)
                self.arm_for_bench_test(controller)
                self.assertTrue(controller.configure_speed(profile))
                self.assertEqual(controller.speed_profile, profile)
                speed_frames = [line for line in serial_port.writes if line.startswith(b'SPEED,')]
                self.assertTrue(speed_frames)
                self.assertTrue(speed_frames[-1].endswith(f',{profile}\n'.encode('ascii')))

    def test_invalid_speed_profile_fails_before_serial_access(self):
        serial_port = FakeSerial()
        with patch.dict('os.environ', {'TAPTRACK_MOTOR_SPEED_PROFILE': 'turbo'}):
            with self.assertRaises(ValueError):
                SerialMotorController(serial_instance=serial_port)
        self.assertEqual(serial_port.writes, [])

    def test_ping_heartbeat_is_sent_during_movement(self):
        serial_port = FakeSerial(bench_mode='four_limits')
        serial_port.command_responses = (
            response(SESSION, 1, 'ACCEPTED', '1'),
            response(SESSION, 1, 'BUSY', '1'),
            response(SESSION, 1, 'ABORTED', '1', 'TARGET_LIMIT_OPEN'),
        )
        controller = self.four_limit_controller(serial_port)
        self.arm_for_bench_test(controller)
        controller.command('Station 1', 'OPEN')
        ping_frames = [line for line in serial_port.writes if line.startswith(b'PING,')]
        self.assertTrue(ping_frames)

    def test_bidirectional_capability_profile_accepts_close(self):
        serial_port = FakeSerial(bench_mode='bidirectional')
        with patch.dict('os.environ', {'TAPTRACK_MOTOR_BENCH_MODE': 'bidirectional'}):
            controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        result = controller.command('Station 2', 'CLOSE')

        self.assertEqual(controller.status_snapshot()['bench_mode'], 'bidirectional')
        self.assertTrue(controller.status_snapshot()['close_available'])
        self.assertEqual(result.outcome, MotorOutcome.COMPLETED)
        last_command = next((line for line in reversed(serial_port.writes) if line.startswith(b'CMD,')), None)
        self.assertEqual(last_command, f'CMD,2,{SESSION},1,4\n'.encode('ascii'))

    def test_each_four_limit_input_inhibits_only_motion_toward_that_target(self):
        cases = (
            ('Station 1', 'OPEN', '1', 'open_inputs', 0),
            ('Station 1', 'CLOSE', '2', 'close_inputs', 0),
            ('Station 2', 'OPEN', '3', 'open_inputs', 1),
            ('Station 2', 'CLOSE', '4', 'close_inputs', 1),
        )
        for station, action, command, input_name, index in cases:
            with self.subTest(station=station, action=action):
                serial_port = FakeSerial(bench_mode='four_limits')
                controller = self.four_limit_controller(serial_port)
                self.arm_for_bench_test(controller)
                getattr(serial_port, input_name)[index] = True

                result = controller.command(station, action)

                self.assertEqual(result.outcome, MotorOutcome.REJECTED)
                self.assertFalse(result.command_transmitted)
                self.assertEqual(sum(frame.startswith(b'CMD,') for frame in serial_port.writes), 0)
                self.assertNotIn(station, controller.status_snapshot()['blocked_stations'])

    def test_four_limit_fault_latch_prevents_manual_recovery(self):
        serial_port = FakeSerial(bench_mode='four_limits')
        serial_port.limit_abort_latched = True
        controller = self.four_limit_controller(serial_port)

        self.assertFalse(controller.recover(
            operator_confirmed_driver_power_isolated=True,
            operator_confirmed_stationary=True,
            operator_confirmed_esp32_power_cycled=True,
        ))
        self.assertFalse(controller.armed)
        self.assertFalse(any(frame.startswith(b'CMD,') for frame in serial_port.writes))

    def test_target_limit_open_is_correlated_and_persisted_as_unknown(self):
        serial_port = FakeSerial(bench_mode='four_limits')
        controller = self.four_limit_controller(serial_port)
        self.arm_for_bench_test(controller)
        serial_port.command_responses = (
            response(SESSION, 1, 'ACCEPTED', '1'),
            response(SESSION, 1, 'BUSY', '1'),
            response(SESSION, 1, 'ABORTED', '1', 'TARGET_LIMIT_OPEN'),
        )

        result = controller.command('Station 1', 'OPEN')

        state = controller.status_snapshot()['persistent_state']
        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertEqual(state['station_positions']['Station 1']['status'], 'unknown')
        self.assertEqual(state['station_positions']['Station 1']['transaction_id'], 1)
        self.assertEqual(state['esp32_last_transaction'], 1)
        self.assertIsNone(state['pending_movement'])
        self.assertIsNone(state['last_completed_transaction'])
        self.assertEqual(sum(frame.startswith(b'CMD,') for frame in serial_port.writes), 1)
        serial_port.command_responses = None
        # The worker polls while the operator still holds the endpoint switch.
        with controller._lock:
            self.assertTrue(controller._connect_locked())
        self.assertEqual(controller.status_snapshot()['endpoint_stops'], {'Station 1': 'OPEN'})
        self.assertNotIn('Station 1', controller.status_snapshot()['blocked_stations'])
        inhibited = controller.command('Station 1', 'OPEN')
        held = controller.command('Station 1', 'CLOSE')
        self.assertEqual(held.outcome, MotorOutcome.REJECTED)
        self.assertFalse(held.command_transmitted)
        serial_port.open_inputs[0] = False
        with controller._lock:
            self.assertTrue(controller._connect_locked())
        reversed_direction = controller.command('Station 1', 'CLOSE')
        self.assertEqual(inhibited.outcome, MotorOutcome.REJECTED)
        self.assertFalse(inhibited.command_transmitted)
        self.assertEqual(reversed_direction.outcome, MotorOutcome.COMPLETED)
        self.assertEqual(reversed_direction.transaction_id, 2)
        self.assertNotIn('Station 1', controller.status_snapshot()['blocked_stations'])
        self.assertEqual(sum(frame.startswith(b'CMD,') for frame in serial_port.writes), 2)

    def test_reopened_endpoint_after_observed_release_is_a_new_fault(self):
        for station, action, command, input_name, index in (
            ('Station 1', 'OPEN', '1', 'open_inputs', 0),
            ('Station 2', 'CLOSE', '4', 'close_inputs', 1),
        ):
            for poll_before_command in (True, False):
                with self.subTest(station=station, poll=poll_before_command):
                    serial_port = FakeSerial(bench_mode='four_limits')
                    controller = self.four_limit_controller(serial_port)
                    self.arm_for_bench_test(controller)
                    serial_port.command_responses = (
                        response(SESSION, 1, 'ACCEPTED', command),
                        response(SESSION, 1, 'BUSY', command),
                        response(SESSION, 1, 'ABORTED', command, 'TARGET_LIMIT_OPEN'),
                    )
                    self.assertEqual(controller.command(station, action).outcome, MotorOutcome.UNCERTAIN)
                    serial_port.command_responses = None
                    inputs = getattr(serial_port, input_name)
                    inputs[index] = False
                    with controller._lock:
                        self.assertTrue(controller._connect_locked())
                    inputs[index] = True
                    if poll_before_command:
                        with controller._lock:
                            self.assertTrue(controller._connect_locked())
                    reverse = 'CLOSE' if action == 'OPEN' else 'OPEN'
                    result = controller.command(station, reverse)
                    self.assertEqual(result.outcome, MotorOutcome.REJECTED)
                    self.assertFalse(result.command_transmitted)
                    inputs[index] = False
                    with controller._lock:
                        self.assertTrue(controller._connect_locked())
                    self.assertIn(station, controller.status_snapshot()['blocked_stations'])
                    self.assertFalse(controller.command(station, reverse).command_transmitted)
                    self.assertEqual(sum(frame.startswith(b'CMD,') for frame in serial_port.writes), 1)

    def test_unqualified_limit_still_blocks_both_directions(self):
        serial_port = FakeSerial(bench_mode='four_limits')
        controller = self.four_limit_controller(serial_port)
        self.arm_for_bench_test(controller)
        serial_port.open_inputs[0] = True
        with controller._lock:
            self.assertTrue(controller._connect_locked())
        serial_port.open_inputs[0] = False
        with controller._lock:
            self.assertTrue(controller._connect_locked())
        self.assertIn('Station 1', controller.status_snapshot()['blocked_stations'])
        self.assertEqual(controller.status_snapshot()['endpoint_stops'], {})
        for action in ('OPEN', 'CLOSE'):
            result = controller.command('Station 1', action)
            self.assertEqual(result.outcome, MotorOutcome.REJECTED)
            self.assertFalse(result.command_transmitted)

    def test_motion_timeout_is_uncertain_persisted_and_never_replayed(self):
        serial_port = FakeSerial(bench_mode='four_limits', command_responses=(
            response(SESSION, 1, 'ACCEPTED', '1'),
            response(SESSION, 1, 'BUSY', '1'),
            response(SESSION, 1, 'ABORTED', '1', 'MOTION_TIMEOUT'),
        ))
        controller = self.four_limit_controller(serial_port)
        self.arm_for_bench_test(controller)

        result = controller.command('Station 1', 'OPEN')
        snapshot = controller.status_snapshot()
        pending = snapshot['persistent_state']['pending_movement']

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertTrue(result.command_transmitted)
        self.assertFalse(controller.armed)
        self.assertEqual(snapshot['fault_code'], 'MOTOR_MOVEMENT_TIMEOUT')
        self.assertEqual(snapshot['persistent_state']['station_positions']['Station 1']['status'], 'unknown')
        self.assertEqual(pending['transaction_id'], 1)
        self.assertEqual(pending['outcome'], 'aborted_motion_timeout')
        self.assertIsNone(snapshot['persistent_state']['last_completed_transaction'])

        writes_before_retry = list(serial_port.writes)
        retry = controller.command('Station 1', 'OPEN')
        self.assertEqual(retry.outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(retry.command_transmitted)
        self.assertEqual(serial_port.writes, writes_before_retry)

    def test_communication_and_travel_abort_reasons_are_uncertain_and_persisted(self):
        cases = (
            ('COMMUNICATION_LOST', 'COMMUNICATION_LOST', 'aborted_communication_lost'),
            ('TRAVEL_LIMIT_REACHED', 'MOTOR_TRAVEL_LIMIT', 'aborted_travel_limit_reached'),
        )
        for reason, fault_code, outcome_name in cases:
            with self.subTest(reason=reason):
                serial_port = FakeSerial(bench_mode='four_limits', command_responses=(
                    response(SESSION, 1, 'ACCEPTED', '1'),
                    response(SESSION, 1, 'BUSY', '1'),
                    response(SESSION, 1, 'ABORTED', '1', reason),
                ))
                controller = self.four_limit_controller(serial_port)
                self.arm_for_bench_test(controller)

                result = controller.command('Station 1', 'OPEN')
                snapshot = controller.status_snapshot()

                self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
                self.assertTrue(result.command_transmitted)
                self.assertFalse(controller.armed)
                self.assertEqual(snapshot['fault_code'], fault_code)
                self.assertEqual(
                    snapshot['persistent_state']['pending_movement']['outcome'], outcome_name,
                )

    def test_endpoint_reverse_required_is_terminal_and_not_retried(self):
        serial_port = FakeSerial(bench_mode='four_limits', command_responses=(
            response(SESSION, 1, 'REJECTED', '2', 'ENDPOINT_REVERSE_REQUIRED'),
        ))
        controller = self.four_limit_controller(serial_port)
        self.arm_for_bench_test(controller)

        rejected = controller.command('Station 1', 'CLOSE')
        serial_port.command_responses = None
        completed = controller.command('Station 1', 'OPEN')

        self.assertEqual(rejected.outcome, MotorOutcome.REJECTED)
        self.assertEqual(rejected.transaction_id, 1)
        self.assertEqual(completed.outcome, MotorOutcome.COMPLETED)
        self.assertEqual(completed.transaction_id, 2)
        self.assertEqual(sum(frame.startswith(b'CMD,') for frame in serial_port.writes), 2)

    def test_invalid_station_or_action_is_rejected_before_serial_access(self):
        serial_port = FakeSerial()
        controller = SerialMotorController(serial_instance=serial_port)
        for station, action in (('Station 3', 'OPEN'), ('Station 1', 'TOGGLE'), (' station 1', 'CLOSE')):
            with self.subTest(station=station, action=action):
                with self.assertRaises(ValueError):
                    controller.command(station, action)
        self.assertEqual(serial_port.writes, [])

    def test_new_process_starts_disarmed_and_sends_no_command(self):
        serial_port = FakeSerial()
        controller = SerialMotorController(serial_instance=serial_port)

        result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(result.command_transmitted)
        self.assertIsNone(result.transaction_id)
        self.assertEqual(serial_port.writes, [])

    def test_ready_timeout_sends_no_command_and_latches_uncertainty(self):
        serial_port = FakeSerial(handshake_override=b'')
        controller = SerialMotorController(serial_instance=serial_port, response_timeout=0.01)

        result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(result.command_transmitted)
        self.assertTrue(all(write.startswith(b'HELLO,') for write in serial_port.writes))
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 0)

    def test_missing_device_and_permission_errors_report_no_command_transmitted(self):
        for error in (FileNotFoundError('device not found'), PermissionError('access denied')):
            class FailingSerial:
                port = None
                dtr = None
                rts = None

                def open(self):
                    raise error

                def close(self):
                    pass

            with self.subTest(error=type(error).__name__):
                controller = SerialMotorController(
                    device='/dev/serial/by-id/test-controller',
                    serial_factory=lambda **kwargs: FailingSerial(),
                )
                controller._unknown = False
                controller._session_id = SESSION
                result = controller.command('Station 1', 'OPEN')

                self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
                self.assertFalse(result.command_transmitted)
                self.assertIsNone(result.transaction_id)
                self.assertIn('operator recovery is required', result.error)

    def test_environment_configuration_and_inactive_dtr_rts_before_open(self):
        serial_port = FakeSerial()
        factory = SerialFactory([serial_port])
        with patch.dict('os.environ', {
            'TAPTRACK_MOTOR_SERIAL_DEVICE': '/dev/ttyUSB1',
            'TAPTRACK_MOTOR_BAUD_RATE': '57600',
            'TAPTRACK_MOTOR_RESPONSE_TIMEOUT_SECONDS': '3.5',
        }):
            controller = SerialMotorController(serial_factory=factory)
            self.arm_for_bench_test(controller)
            controller.command('Station 1', 'OPEN')
        self.assertEqual(factory.calls[0], {'port': None, 'baudrate': 57600, 'timeout': 3.5})
        self.assertEqual(serial_port.port, '/dev/ttyUSB1')
        self.assertFalse(serial_port.dtr)
        self.assertFalse(serial_port.rts)
        self.assertTrue(serial_port.opened)

    def test_close_closes_the_shared_serial_port_and_prevents_future_commands(self):
        serial_port = FakeSerial()
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        controller.close()
        controller.close()

        self.assertTrue(serial_port.closed)
        result = controller.command('Station 1', 'OPEN')
        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(any(write.startswith(b'CMD,') for write in serial_port.writes))

    def test_invalid_frames_and_transaction_ids_are_rejected(self):
        invalid_frames = (
            b'RSP,2,,1,ACCEPTED,1\n',
            b'RSP,2,' + SESSION.encode() + b',01,ACCEPTED,1\n',
            b'RSP,2,' + SESSION.encode() + b',4294967296,ACCEPTED,1\n',
            b'RSP,2,' + SESSION.encode() + b',18446744073709551617,ACCEPTED,1\n',
            b'RSP,2,' + SESSION.encode() + b',1,ACCEPTED,1\r\n',
            b'RSP,2,' + SESSION.encode() + b',1,ACCEPTED,1,EXTRA\n',
            b'RSP,2,' + SESSION.encode() + b',1,ACCEPTED,1',
            b'RSP,2,' + SESSION.encode() + b',1,ACCEPTED,1,' + b'X' * MAX_FRAME_BYTES + b'\n',
        )
        for frame in invalid_frames:
            with self.subTest(frame=frame[:40]):
                serial_port = FakeSerial(command_responses=(frame,))
                controller = SerialMotorController(serial_instance=serial_port)
                self.arm_for_bench_test(controller)
                result = controller.command('Station 1', 'OPEN')
                self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
                self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_mismatched_session_transaction_command_and_order_latch_uncertainty(self):
        cases = (
            (response(NEW_SESSION, 1, 'ACCEPTED', '1'),),
            (response(SESSION, 2, 'ACCEPTED', '1'),),
            (response(SESSION, 1, 'ACCEPTED', '2'),),
            (response(SESSION, 1, 'BUSY', '1'),),
            (response(SESSION, 1, 'ACCEPTED', '1'), response(SESSION, 1, 'DONE', '1')),
            (response(SESSION, 1, 'ACCEPTED', '1'), response(SESSION, 1, 'ACCEPTED', '1')),
        )
        for command_responses in cases:
            with self.subTest(command_responses=command_responses):
                serial_port = FakeSerial(command_responses=command_responses)
                controller = SerialMotorController(serial_instance=serial_port)
                self.arm_for_bench_test(controller)
                result = controller.command('Station 1', 'OPEN')
                self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
                second = controller.command('Station 1', 'OPEN')
                self.assertEqual(second.outcome, MotorOutcome.UNCERTAIN)
                self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_firmware_busy_rejection_is_busy_and_not_retried(self):
        serial_port = FakeSerial(command_responses=(response(SESSION, 1, 'REJECTED', '1', 'BUSY'),))
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)
        result = controller.command('Station 1', 'OPEN')
        self.assertEqual(result.outcome, MotorOutcome.BUSY)
        self.assertTrue(result.busy)
        self.assertTrue(result.command_transmitted)
        self.assertFalse(result.accepted)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_firmware_bad_command_rejection_is_terminal_without_retry(self):
        serial_port = FakeSerial(command_responses=(response(SESSION, 1, 'REJECTED', '1', 'BAD_COMMAND'),))
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.REJECTED)
        self.assertTrue(result.command_transmitted)
        self.assertTrue(controller.armed)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_target_limit_rejection_consumes_transaction_and_next_command_stays_correlated(self):
        serial_port = FakeSerial(command_responses=(
            response(SESSION, 1, 'REJECTED', '1', 'TARGET_LIMIT_ACTIVE'),
        ))
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        rejected = controller.command('Station 1', 'OPEN')
        serial_port.command_responses = None
        completed = controller.command('Station 2', 'OPEN')

        self.assertEqual(rejected.outcome, MotorOutcome.REJECTED)
        self.assertEqual(rejected.transaction_id, 1)
        self.assertEqual(completed.outcome, MotorOutcome.COMPLETED)
        self.assertEqual(completed.transaction_id, 2)
        self.assertEqual(serial_port.last_transaction_id, 2)
        self.assertTrue(controller.armed)

    def test_firmware_error_frame_latches_transmitted_command_as_uncertain(self):
        serial_port = FakeSerial(command_responses=(f'ERR,2,{SESSION},BAD_FRAME\n'.encode('ascii'),))
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertTrue(result.command_transmitted)
        self.assertEqual(controller.command('Station 1', 'OPEN').outcome, MotorOutcome.UNCERTAIN)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_crlf_ready_frame_is_rejected_by_lf_only_parser(self):
        serial_port = FakeSerial(
            handshake_override=f'READY,2,{SESSION},0123456789abcdef,0,IDLE\r\n'.encode('ascii'),
        )
        controller = SerialMotorController(serial_instance=serial_port, response_timeout=0.01)

        self.assertFalse(controller.recover(
            operator_confirmed_driver_power_isolated=True,
            operator_confirmed_stationary=True,
            operator_confirmed_esp32_power_cycled=True,
        ))
        self.assertFalse(any(write.startswith(b'CMD,') for write in serial_port.writes))

    def test_timeout_at_each_response_phase_latches_and_never_retries(self):
        for partial_sequence in ((), (response(SESSION, 1, 'ACCEPTED', '1'),), (
            response(SESSION, 1, 'ACCEPTED', '1'), response(SESSION, 1, 'BUSY', '1'),
        )):
            with self.subTest(partial_sequence=partial_sequence):
                serial_port = FakeSerial(command_responses=partial_sequence)
                controller = SerialMotorController(serial_instance=serial_port, response_timeout=0.1)
                self.arm_for_bench_test(controller)
                result = controller.command('Station 1', 'OPEN')
                self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
                self.assertTrue(result.command_transmitted)
                controller.command('Station 1', 'OPEN')
                self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_command_write_failure_reports_transmission_as_unknown(self):
        class CommandWriteFailure(FakeSerial):
            def write(self, payload):
                if payload.startswith(b'CMD,2,'):
                    self.writes.append(payload)
                    raise OSError('serial write failed')
                return super().write(payload)

        serial_port = CommandWriteFailure()
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertIsNone(result.command_transmitted)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_disconnect_at_write_and_response_phases_latches(self):
        for command_responses in (
            (OSError('disconnect after command'),),
            (response(SESSION, 1, 'ACCEPTED', '1'), OSError('disconnect after accepted')),
            (response(SESSION, 1, 'ACCEPTED', '1'), response(SESSION, 1, 'BUSY', '1'), OSError('disconnect after busy')),
        ):
            with self.subTest(command_responses=command_responses):
                serial_port = FakeSerial(command_responses=command_responses)
                controller = SerialMotorController(serial_instance=serial_port)
                self.arm_for_bench_test(controller)
                result = controller.command('Station 1', 'OPEN')
                self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
                self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_ready_or_reset_frame_during_transaction_is_uncertain(self):
        serial_port = FakeSerial(command_responses=(b'READY,2,' + NEW_SESSION.encode() + b',0123456789abcdef\n',))
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)
        result = controller.command('Station 1', 'OPEN')
        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_mismatched_handshake_fails_closed_without_movement(self):
        serial_port = FakeSerial(handshake_override=b'READY,2,' + SESSION.encode() + b',0000000000000000\n')
        controller = SerialMotorController(serial_instance=serial_port, response_timeout=0.01)
        self.assertFalse(controller.recover(
            operator_confirmed_driver_power_isolated=True,
            operator_confirmed_stationary=True,
            operator_confirmed_esp32_power_cycled=True,
        ))
        self.assertTrue(all(write.startswith(b'HELLO,') for write in serial_port.writes))
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 0)
        self.assertEqual(len(serial_port.writes), 1)

    def test_pending_unsolicited_frame_blocks_next_movement_write(self):
        serial_port = FakeSerial()
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)
        self.assertEqual(controller.command('Station 1', 'OPEN').outcome, MotorOutcome.COMPLETED)
        serial_port.responses.append(response(SESSION, 1, 'DONE', '1'))

        second_result = controller.command('Station 1', 'OPEN')

        self.assertEqual(second_result.outcome, MotorOutcome.UNCERTAIN)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_concurrent_call_is_rejected_without_second_command(self):
        serial_port = FakeSerial(block_command_read=True)
        controller = SerialMotorController(serial_instance=serial_port, response_timeout=2)
        self.arm_for_bench_test(controller)
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(controller.command, 'Station 1', 'OPEN')
            self.assertTrue(serial_port.read_started.wait(timeout=1))
            overlap = controller.command('Station 2', 'OPEN')
            serial_port.release_read.set()
            first_result = first.result(timeout=2)
        self.assertEqual(overlap.outcome, MotorOutcome.BUSY)
        self.assertEqual(first_result.outcome, MotorOutcome.COMPLETED)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), 1)

    def test_recovery_requires_both_operator_confirmations_and_sends_no_command(self):
        old_port = FakeSerial(command_responses=(response(SESSION, 1, 'ACCEPTED', '1'),))
        new_port = FakeSerial(session_ids=[NEW_SESSION])
        factory = SerialFactory([old_port, new_port])
        controller = SerialMotorController(serial_factory=factory, response_timeout=0.1)
        self.arm_for_bench_test(controller)
        self.assertEqual(controller.command('Station 1', 'OPEN').outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(controller.recover(operator_confirmed_stationary=True, operator_confirmed_esp32_power_cycled=True))
        self.assertFalse(controller.recover(operator_confirmed_driver_power_isolated=True, operator_confirmed_esp32_power_cycled=True))
        self.assertTrue(controller.recover(
            operator_confirmed_driver_power_isolated=True,
            operator_confirmed_stationary=True,
            operator_confirmed_esp32_power_cycled=True,
        ))
        self.assertFalse(any(write.startswith(b'CMD,') for write in new_port.writes))
        self.assertTrue(all(write.startswith((b'HELLO,', b'STATUS,')) for write in new_port.writes))

    def test_persistent_state_survives_restart_and_corrupt_state_fails_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / 'motor-state.json'
            serial_port = FakeSerial()
            controller = SerialMotorController(serial_instance=serial_port, state_path=state_path)
            self.arm_for_bench_test(controller)
            controller.command('Station 1', 'OPEN')

            persisted = json.loads(state_path.read_text(encoding='utf-8'))
            self.assertEqual(persisted['esp32_session'], SESSION)
            self.assertEqual(persisted['last_completed_transaction'], 1)
            self.assertIsNone(persisted['pending_movement'])

            state_path.write_text('{corrupt', encoding='utf-8')
            restarted = SerialMotorController(serial_instance=FakeSerial(), state_path=state_path)
            self.assertFalse(restarted.armed)
            self.assertIn('Physical position is unknown', restarted.status_snapshot()['recovery_reason'])

    def test_clean_shutdown_is_recorded_without_erasing_pending_movement(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / 'motor-state.json'
            port = FakeSerial()
            controller = SerialMotorController(serial_instance=port, state_path=state_path)
            self.arm_for_bench_test(controller)
            controller.close()
            clean_state = json.loads(state_path.read_text(encoding='utf-8'))
            self.assertTrue(clean_state['clean_shutdown'])
            self.assertIsNone(clean_state['pending_movement'])

            interrupted = {
                **clean_state,
                'clean_shutdown': False,
                'pending_movement': {
                    'station': 'Station 1',
                    'action': 'OPEN',
                    'transaction_id': 1,
                    'esp32_session': SESSION,
                },
            }
            state_path.write_text(json.dumps(interrupted), encoding='utf-8')
            restarted = SerialMotorController(serial_instance=FakeSerial(), state_path=state_path)
            restarted.close()
            after_stop = json.loads(state_path.read_text(encoding='utf-8'))
            self.assertFalse(after_stop['clean_shutdown'])
            self.assertEqual(after_stop['pending_movement']['transaction_id'], 1)

    def test_clean_service_restart_preserves_history_but_does_not_restore_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / 'motor-state.json'
            first_port = FakeSerial()
            controller = SerialMotorController(serial_instance=first_port, state_path=state_path)
            self.arm_for_bench_test(controller)
            self.assertEqual(controller.command('Station 1', 'OPEN').outcome, MotorOutcome.COMPLETED)
            controller.close()
            clean_state = json.loads(state_path.read_text(encoding='utf-8'))
            self.assertTrue(clean_state['clean_shutdown'])

            restarted_port = FakeSerial()
            restarted_port.last_transaction_id = 1
            restarted = SerialMotorController(serial_instance=restarted_port, state_path=state_path)
            self.assertTrue(restarted._connect_locked())

            state = json.loads(state_path.read_text(encoding='utf-8'))
            self.assertFalse(state['clean_shutdown'])
            self.assertEqual(state['esp32_last_transaction'], 1)
            self.assertFalse(restarted.armed)
            self.assertFalse(any(frame.startswith(b'CMD,') for frame in restarted_port.writes))

    def test_original_limit_abort_reason_is_not_overwritten_by_secondary_fault(self):
        serial_port = FakeSerial(command_responses=(
            response(SESSION, 1, 'ACCEPTED', '1'),
            response(SESSION, 1, 'BUSY', '1'),
            response(SESSION, 1, 'ABORTED', '1', 'LIMIT_INPUT_OPEN'),
        ))
        controller = SerialMotorController(serial_instance=serial_port)
        self.arm_for_bench_test(controller)

        result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        snapshot = controller.status_snapshot()
        self.assertTrue(controller.armed)
        self.assertFalse(snapshot['safety_recovery_required'])
        self.assertIn('Station 1 OPEN limit (GPIO15)', snapshot['blocked_stations']['Station 1']['reason'])
        command_count = sum(write.startswith(b'CMD,') for write in serial_port.writes)
        blocked = controller.command('Station 1', 'OPEN')
        self.assertEqual(blocked.outcome, MotorOutcome.REJECTED)
        self.assertFalse(blocked.command_transmitted)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in serial_port.writes), command_count)

        serial_port.command_responses = None
        other_station = controller.command('Station 2', 'OPEN')
        self.assertEqual(other_station.outcome, MotorOutcome.COMPLETED)

    def test_pending_movement_survives_restart_and_is_never_replayed(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / 'motor-state.json'
            state_path.write_text(json.dumps({
                'schema': 1,
                'clean_shutdown': False,
                'station_positions': {},
                'station_faults': {},
                'last_completed_transaction': None,
                'esp32_last_transaction': 1,
                'esp32_session': SESSION,
                'pending_movement': {
                    'station': 'Station 1',
                    'action': 'OPEN',
                    'transaction_id': 1,
                    'esp32_session': SESSION,
                },
                'unresolved_safety_fault': None,
            }), encoding='utf-8')
            port = FakeSerial()
            controller = SerialMotorController(serial_instance=port, state_path=state_path)

            self.assertTrue(controller._connect_locked())
            snapshot = controller.status_snapshot()
            self.assertFalse(controller.armed)
            self.assertEqual(snapshot['fault_code'], 'INTERRUPTED_MOVEMENT')
            self.assertIsNotNone(snapshot['persistent_state']['pending_movement'])
            self.assertFalse(any(write.startswith(b'CMD,') for write in port.writes))

    def test_persisted_primary_fault_survives_restart_with_pending_movement(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / 'motor-state.json'
            state_path.write_text(json.dumps({
                'schema': 1,
                'clean_shutdown': False,
                'station_positions': {},
                'station_faults': {},
                'last_completed_transaction': None,
                'esp32_last_transaction': 1,
                'esp32_session': SESSION,
                'pending_movement': {
                    'station': 'Station 1',
                    'action': 'OPEN',
                    'transaction_id': 1,
                    'esp32_session': SESSION,
                },
                'unresolved_safety_fault': {
                    'code': 'EMERGENCY_STOP',
                    'reason': 'Emergency stop circuit opened during the prior movement.',
                    'related_faults': 17,
                },
            }), encoding='utf-8')

            controller = SerialMotorController(serial_instance=FakeSerial(), state_path=state_path)
            fault = controller.status_snapshot()['persistent_state']['unresolved_safety_fault']

            self.assertEqual(controller.status_snapshot()['fault_code'], 'EMERGENCY_STOP')
            self.assertEqual(
                controller.status_snapshot()['recovery_reason'],
                'Emergency stop circuit opened during the prior movement.',
            )
            self.assertEqual(fault['related_faults'], [{
                'code': 'INTERRUPTED_MOVEMENT',
                'reason': 'Interrupted movement was recorded before the previous process stopped; manual safety recovery is required.',
            }])

    def test_journal_write_failure_refuses_to_transmit_motor_command(self):
        port = FakeSerial()
        controller = SerialMotorController(serial_instance=port)
        self.arm_for_bench_test(controller)
        initial_command_count = sum(write.startswith(b'CMD,') for write in port.writes)

        with patch.object(controller, '_persist_state', return_value=False):
            result = controller.command('Station 1', 'OPEN')

        self.assertEqual(result.outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(result.command_transmitted)
        self.assertEqual(sum(write.startswith(b'CMD,') for write in port.writes), initial_command_count)

    def test_recovery_refuses_same_session_and_keeps_latch(self):
        old_port = FakeSerial(command_responses=(response(SESSION, 1, 'ACCEPTED', '1'),))
        same_session_port = FakeSerial()
        controller = SerialMotorController(
            serial_factory=SerialFactory([old_port, same_session_port]),
            response_timeout=0.1,
        )
        self.arm_for_bench_test(controller)
        self.assertEqual(controller.command('Station 1', 'OPEN').outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(controller.recover(
            operator_confirmed_driver_power_isolated=True,
            operator_confirmed_stationary=True,
            operator_confirmed_esp32_power_cycled=True,
        ))
        self.assertEqual(controller.command('Station 1', 'OPEN').outcome, MotorOutcome.UNCERTAIN)
        self.assertFalse(any(write.startswith(b'CMD,') for write in same_session_port.writes))


if __name__ == '__main__':
    unittest.main()
