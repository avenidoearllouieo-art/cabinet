"""Prototype V2 serial controller for the TapTrack bench motor firmware.

This module provides protocol correlation, not authentication, durable replay
protection, physical position feedback, or production safety.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import secrets
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable


DEFAULT_BAUD_RATE = 115200
DEFAULT_RESPONSE_TIMEOUT_SECONDS = 12.0
DEFAULT_HANDSHAKE_ATTEMPTS = 3
HEALTH_POLL_SECONDS = 2.0
HEALTH_MAX_AGE_SECONDS = 3.0
OPEN_PRECHECK_SECONDS = 0.5
OPEN_REQUEST_EXPIRED = 'OPEN request expired before serial transmission.'
OPEN_STATUS_EXPIRED = 'OPEN safety STATUS expired before serial transmission.'
CLOSE_UNAVAILABLE = 'CLOSE unavailable in bench-test mode: BENCH_OPEN_ONLY.'
MAX_FRAME_BYTES = 96
MAX_TRANSACTION_ID = 0xFFFFFFFF
logger = logging.getLogger(__name__)

BENCH_MODES = {'open_only', 'bidirectional', 'four_limits', 'station2_relay', 'station2_relay_motion'}
RELAY_STAGE_INHIBIT = 'Station 2 relay migration is not commissioned; no motor command was sent.'
MOTOR_SPEED_PROFILES = {'conservative', 'medium', 'fast'}


def relay_motion_confirmed() -> bool:
    return all(os.environ.get(name, '').strip().lower() == 'true' for name in (
        'TAPTRACK_MOTOR_ACTUATION_ENABLED',
        'TAPTRACK_MOTOR_LIMIT_SWITCHES_INSTALLED',
        'TAPTRACK_MOTOR_ESTOP_INSTALLED',
        'TAPTRACK_MOTOR_RECOVERY_PROCEDURE_APPROVED',
        'TAPTRACK_MOTOR_INDEPENDENT_STOP_VERIFIED',
        'TAPTRACK_MOTOR_RELAY_CONFIGURATION_VERIFIED',
        'TAPTRACK_CABINET_WORKFLOW_INGRESS_VERIFIED',
    ))


def configured_bench_mode() -> str:
    mode = os.environ.get('TAPTRACK_MOTOR_BENCH_MODE', 'open_only').strip().lower()
    if mode not in BENCH_MODES:
        raise RuntimeError(
            'TAPTRACK_MOTOR_BENCH_MODE must be open_only, bidirectional, four_limits, '
            'station2_relay, or station2_relay_motion.'
        )
    return mode

COMMANDS = {
    ('Station 1', 'OPEN'): '1',
    ('Station 1', 'CLOSE'): '2',
    ('Station 2', 'OPEN'): '3',
    ('Station 2', 'CLOSE'): '4',
}
VALID_REASONS = {'BUSY', 'BAD_COMMAND', 'STALE_SESSION', 'STALE_TRANSACTION', 'DUPLICATE_TRANSACTION'}
VALID_REASONS |= {'BENCH_OPEN_ONLY', 'STOP_LATCHED', 'TARGET_LIMIT_ACTIVE', 'ENDPOINT_REVERSE_REQUIRED'}
SESSION_PATTERN = re.compile(r'^[0-9a-f]{16}$')
NONCE_PATTERN = re.compile(r'^[0-9a-f]{16}$')
TRANSACTION_PATTERN = re.compile(r'^[1-9][0-9]{0,9}$')


class MotorOutcome(str, Enum):
    BUSY = 'busy'
    COMPLETED = 'completed'
    REJECTED = 'rejected'
    UNCERTAIN = 'uncertain'


@dataclass(frozen=True)
class MotorCommandResult:
    station: str
    action: str
    command: str
    outcome: MotorOutcome
    session_id: str | None = None
    transaction_id: int | None = None
    command_transmitted: bool | None = False
    responses: tuple[str, ...] = ()
    error: str | None = None
    # Current HTTP request reused history or was inhibited before dispatch.
    dispatch_skipped: bool = False

    @property
    def accepted(self) -> bool:
        return any(',ACCEPTED,' in response for response in self.responses)

    @property
    def busy(self) -> bool:
        return self.outcome == MotorOutcome.BUSY or any(',BUSY,' in response for response in self.responses)


class _ProtocolError(ValueError):
    pass


class _RequestExpired(TimeoutError):
    pass


class SerialMotorController:
    """Serialize one V2 command through its matching terminal response."""

    def __init__(
        self,
        *,
        device: str | None = None,
        baud_rate: int | None = None,
        response_timeout: float | None = None,
        serial_instance=None,
        serial_factory: Callable | None = None,
        state_path: str | os.PathLike | None = None,
        speed_profile: str | None = None,
    ) -> None:
        self.device = device or os.environ.get('TAPTRACK_MOTOR_SERIAL_DEVICE', '').strip()
        self.baud_rate = baud_rate if baud_rate is not None else int(
            os.environ.get('TAPTRACK_MOTOR_BAUD_RATE', str(DEFAULT_BAUD_RATE))
        )
        self.response_timeout = response_timeout if response_timeout is not None else float(os.environ.get('TAPTRACK_MOTOR_RESPONSE_TIMEOUT_SECONDS', str(DEFAULT_RESPONSE_TIMEOUT_SECONDS)))
        self.bench_mode = configured_bench_mode()
        configured_profile = speed_profile or os.environ.get('TAPTRACK_MOTOR_SPEED_PROFILE', 'conservative').strip().lower()
        if configured_profile not in MOTOR_SPEED_PROFILES:
            raise ValueError('TAPTRACK_MOTOR_SPEED_PROFILE must be conservative, medium, or fast.')
        self.speed_profile = configured_profile
        if not self.device and serial_instance is None and serial_factory is None:
            raise ValueError('A serial device path is required.')
        if self.baud_rate <= 0 or not math.isfinite(self.response_timeout) or self.response_timeout <= 0:
            raise ValueError('Baud rate and response timeout must be positive.')

        self._serial = serial_instance
        self._serial_factory = serial_factory
        configured_state_path = state_path or os.environ.get('TAPTRACK_MOTOR_STATE_PATH')
        self._test_state_directory = None
        if configured_state_path:
            self.state_path = Path(configured_state_path)
        elif serial_instance is not None or serial_factory is not None:
            self._test_state_directory = tempfile.TemporaryDirectory(prefix='taptrack-motor-test-')
            self.state_path = Path(self._test_state_directory.name) / 'motor-state.json'
        else:
            self.state_path = Path('/var/lib/taptrack/motor-state.json')
        self._state_load_status = 'loading'
        self._state = self._load_state()
        self._startup_state_condition = self._state_load_status
        self._lock = threading.Lock()
        self._session_id: str | None = None
        self._next_transaction_id = 1
        # No persistent journal exists; every new process starts disarmed.
        self._unknown = True
        self._closed = False
        self._communication_ready = False
        self._connection_state = 'disconnected'
        self._safety = None
        self._resume_candidate = False
        self._resume_safety = None
        self._health_checked_at: float | None = None
        self._fault_session_id = None
        self._recovery_reason = 'Physical position is unknown after service startup; operator recovery is required.'
        self._fault_code = 'PHYSICAL_POSITION_UNKNOWN'
        persisted_fault = self._state.get('unresolved_safety_fault')
        if isinstance(persisted_fault, dict):
            code = persisted_fault.get('code')
            reason = persisted_fault.get('reason')
            if isinstance(code, str) and code and isinstance(reason, str) and reason:
                self._fault_code = code
                self._recovery_reason = reason
        if self._state.get('pending_movement') is not None:
            self._latch(
                'Interrupted movement was recorded before the previous process stopped; manual safety recovery is required.',
                fault_code='INTERRUPTED_MOVEMENT',
            )
        self._stop = threading.Event()
        self._worker = None

    def _load_state(self) -> dict:
        try:
            if not self.state_path.exists():
                self._state_load_status = 'missing'
                return self._default_state()
            raw = json.loads(self.state_path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict) or raw.get('schema') != 1:
                self._state_load_status = 'corrupt_or_outdated'
                return self._default_state()
            state = self._default_state()
            state.update(raw)
            if (
                not isinstance(state.get('station_positions'), dict)
                or not isinstance(state.get('station_faults'), dict)
                or not isinstance(state.get('endpoint_stops'), dict)
                or not isinstance(state.get('clean_shutdown'), bool)
                or (state.get('pending_movement') is not None and not isinstance(state.get('pending_movement'), dict))
                or (state.get('unresolved_safety_fault') is not None and not isinstance(state.get('unresolved_safety_fault'), dict))
            ):
                self._state_load_status = 'corrupt_or_outdated'
                return self._default_state()
            self._state_load_status = 'loaded'
            return state
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            self._state_load_status = 'corrupt_or_unreadable'
            logger.warning('motor_state_load_failed path=%s; using fail-safe state', self.state_path)
            return self._default_state()

    @staticmethod
    def _default_state() -> dict:
        return {
            'schema': 1,
            'clean_shutdown': False,
            'station_positions': {},
            'station_faults': {},
            'endpoint_stops': {},
            'last_completed_transaction': None,
            'esp32_last_transaction': None,
            'pending_movement': None,
            'esp32_session': None,
            'unresolved_safety_fault': None,
        }

    def _persist_state(self, **changes) -> bool:
        state = dict(self._state)
        state.update(changes)
        state['schema'] = 1
        if state == self._state:
            return True
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary_name = tempfile.mkstemp(prefix='.motor-state-', dir=str(self.state_path.parent))
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                    json.dump(state, handle, sort_keys=True)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary_name, self.state_path)
                if os.name == 'posix':
                    directory_fd = os.open(self.state_path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
            except Exception:
                try:
                    os.unlink(temporary_name)
                except OSError:
                    pass
                raise
            self._state = state
            self._state_load_status = 'loaded'
            return True
        except OSError:
            logger.exception('motor_state_persist_failed path=%s', self.state_path)
            return False

    def start(self) -> None:
        """Start communication only. This never arms or dispatches a command."""
        with self._lock:
            if self._worker is not None or self._closed:
                return
            self._persist_state(clean_shutdown=False)
            self._worker = threading.Thread(target=self._connection_loop, name='motor-connection', daemon=True)
            self._worker.start()

    def _connection_loop(self) -> None:
        delays = (1, 2, 4, 8, 15)
        attempt = 0
        while not self._stop.is_set():
            if not self._lock.acquire(blocking=False):
                self._stop.wait(0.1)
                continue
            try:
                if self._closed:
                    return
                connected = self._connect_locked()
            finally:
                self._lock.release()
            delay = HEALTH_POLL_SECONDS if connected else delays[min(attempt, len(delays) - 1)]
            attempt = 0 if connected else attempt + 1
            self._stop.wait(delay)

    def _latch(self, reason: str, *, fault_code: str = 'SAFETY_FAULT') -> None:
        if not self._unknown or self._fault_session_id is None:
            self._fault_session_id = self._session_id
        existing = self._recovery_reason or ''
        preserve_existing = bool(
            self._unknown
            and existing
            and self._fault_code not in (None, 'PHYSICAL_POSITION_UNKNOWN')
            and existing != reason
        )
        persisted_related = (self._state.get('unresolved_safety_fault') or {}).get('related_faults')
        related_faults = [
            item for item in persisted_related
            if isinstance(item, dict)
            and isinstance(item.get('code'), str)
            and isinstance(item.get('reason'), str)
        ] if isinstance(persisted_related, list) else []
        if preserve_existing:
            observation = {'code': fault_code, 'reason': reason}
            if observation not in related_faults:
                related_faults = (related_faults + [observation])[-8:]
        else:
            self._recovery_reason = reason
            self._fault_code = fault_code
        self._unknown = True
        unresolved_fault = {
            'code': self._fault_code,
            'reason': self._recovery_reason,
            'esp32_session': self._session_id,
        }
        if related_faults:
            unresolved_fault['related_faults'] = related_faults
        self._persist_state(unresolved_safety_fault=unresolved_fault)

    def _latch_stop(self, reason: str) -> None:
        if self._safety is not None:
            self._safety['stop_latched'] = True
        self._latch(reason, fault_code='EMERGENCY_STOP')

    @staticmethod
    def _limit_gpio(station: str) -> str:
        return {'Station 1': 'GPIO15', 'Station 2': 'GPIO17'}.get(station, 'unknown GPIO')

    @staticmethod
    def _action_for_command(command: str) -> str:
        return {'1': 'OPEN', '2': 'CLOSE', '3': 'OPEN', '4': 'CLOSE'}.get(command, 'unknown-direction')

    def _qualified_endpoint(self, station: str, session: str | None) -> str | None:
        # Only a correlated TARGET_LIMIT_OPEN response creates this record.
        # A legacy LIMIT_INPUT_OPEN fault is never reclassified automatically.
        if self.bench_mode != 'four_limits' or session is None:
            return None
        record = self._state.get('endpoint_stops', {}).get(station)
        if (isinstance(record, dict) and record.get('esp32_session') == session
                and record.get('action') in ('OPEN', 'CLOSE')):
            return record['action']
        return None

    def _held_qualified_endpoint(self, station: str, session: str | None) -> str | None:
        endpoint = self._qualified_endpoint(station, session)
        record = self._state.get('endpoint_stops', {}).get(station, {})
        return endpoint if endpoint and record.get('release_observed') is not True else None

    def _observe_endpoint_releases(self, safety: dict, session: str) -> bool:
        # Keep the directional inhibit, but stop exempting an input from fault
        # detection once its release has been observed in this ESP32 session.
        endpoints = dict(self._state.get('endpoint_stops') or {})
        for station in ('Station 1', 'Station 2'):
            endpoint = self._held_qualified_endpoint(station, session)
            if endpoint and safety['motion'] == 'IDLE':
                inputs = safety['open_inputs'] if endpoint == 'OPEN' else safety.get('close_inputs', {})
                if inputs.get(station) is False:
                    endpoints[station] = {**endpoints[station], 'release_observed': True}
        if endpoints == self._state.get('endpoint_stops', {}):
            return True
        return self._persist_state(endpoint_stops=endpoints)

    def _block_station_for_limit(
        self,
        station: str,
        reason: str,
        *,
        transaction_id: int | None = None,
        session_id: str | None = None,
        action: str | None = None,
    ) -> bool:
        faults = dict(self._state.get('station_faults') or {})
        fault = {
            'code': 'LIMIT_INPUT_OPEN',
            'reason': reason,
        }
        if self.bench_mode == 'open_only':
            fault['gpio'] = self._limit_gpio(station)
        elif action is not None:
            fault['endpoint'] = action
        faults.setdefault(station, fault)
        positions = dict(self._state.get('station_positions') or {})
        positions[station] = {'status': 'unknown', 'reason': reason}
        if transaction_id is not None:
            faults[station] = {
                **faults[station],
                'transaction_id': transaction_id,
                'esp32_session': session_id,
            }
        pending = None if transaction_id is not None else self._state.get('pending_movement')
        return self._persist_state(
            station_faults=faults,
            station_positions=positions,
            esp32_last_transaction=transaction_id if transaction_id is not None else self._state.get('esp32_last_transaction'),
            pending_movement=pending,
        )

    def _disconnect(self, *, intentional: bool = False) -> None:
        can_resume = (
            not self._unknown
            and self._state.get('pending_movement') is None
            and self._safety is not None
        )
        self._resume_candidate = can_resume and not intentional
        self._resume_safety = dict(self._safety) if self._resume_candidate else None
        if not self._unknown and not intentional:
            self._latch(
                'Serial communication interrupted; reconnecting. Physical readiness remains unverified.',
                fault_code='SERIAL_COMMUNICATION_INTERRUPTED',
            )
        self._communication_ready = False
        self._connection_state = 'disconnected'
        self._safety = None
        self._health_checked_at = None
        port, self._serial = self._serial, None
        if port is not None:
            try:
                port.close()
            except Exception:
                logger.warning('motor_serial_close_failed', exc_info=True)

    def _read_safety(self, port, session: str, *, deadline: float | None = None) -> dict:
        nonce = secrets.token_hex(8)
        self._write_frame(port, f'STATUS,2,{nonce}\n'.encode('ascii'), deadline=deadline)
        read_deadline = time.monotonic() + self.response_timeout if deadline is None else deadline
        fields = self._decode_fields(self._read_frame(port, read_deadline))
        expected_length, capability = {
            'open_only': (10, 'BENCH_OPEN_ONLY'),
            'bidirectional': (10, 'BENCH_BIDIRECTIONAL'),
            'four_limits': (13, 'BENCH_NC_ENDPOINT'),
            'station2_relay': (11, 'RELAY_S2_DIAG_V1'),
            'station2_relay_motion': (11, 'RELAY_S2_MOTION_V1'),
        }[self.bench_mode]
        if (len(fields) != expected_length or fields[:2] != ['STATE', '2']
                or fields[2:4] != [session, nonce] or fields[-1] != capability
                or fields[5] not in ('IDLE', 'MOVING', 'DRAINING')
                or any(value not in ('0', '1') for value in fields[6:-1])
                or not (TRANSACTION_PATTERN.fullmatch(fields[4]) or fields[4] == '0')
                or int(fields[4]) > MAX_TRANSACTION_ID):
            raise _ProtocolError('Missing, incompatible, or uncorrelated motor safety status.')
        if self.bench_mode in ('station2_relay', 'station2_relay_motion'):
            return {
                'last_transaction': int(fields[4]),
                'motion': fields[5],
                'stop_latched': fields[6] == '1',
                'open_inputs': {'Station 2': fields[7] == '1'},
                'close_inputs': {'Station 2': fields[8] == '1'},
                'limit_abort_latched': fields[9] == '1',
            }
        safety = {
            'last_transaction': int(fields[4]),
            'motion': fields[5],
            'stop_latched': fields[6] == '1',
            'open_inputs': {'Station 1': fields[7] == '1', 'Station 2': fields[8] == '1'},
            'limit_abort_latched': False,
        }
        if self.bench_mode == 'four_limits':
            safety['close_inputs'] = {'Station 1': fields[9] == '1', 'Station 2': fields[10] == '1'}
            safety['limit_abort_latched'] = fields[11] == '1'
        return safety

    def _connect_locked(self) -> bool:
        self._connection_state = 'connecting'
        try:
            port = self._get_serial()
            self._ensure_no_pending_input(port)
            session, last, motion = self._handshake(port, attempts=DEFAULT_HANDSHAKE_ATTEMPTS)
            safety = self._read_safety(port, session)
            if safety['last_transaction'] != last or safety['motion'] != motion:
                raise _ProtocolError('ESP32 state changed during status exchange.')
            expected_session = self._session_id or self._state.get('esp32_session')
            expected_transaction = (
                self._next_transaction_id - 1
                if self._session_id is not None
                else self._state.get('esp32_last_transaction')
            )
            if expected_session is not None:
                if session != expected_session:
                    self._latch(
                        'ESP32 restarted or session changed; continuity could not be established.',
                        fault_code='ESP32_SESSION_CHANGED',
                    )
                elif expected_transaction is not None and last != expected_transaction and self._state.get('pending_movement') is None:
                    self._latch(
                        'ESP32 transaction history changed; continuity could not be established.',
                        fault_code='TRANSACTION_HISTORY_CHANGED',
                    )
            persisted_pending = self._state.get('pending_movement')
            if persisted_pending is not None:
                self._latch(
                    'Interrupted movement was recorded before the previous process stopped; manual safety recovery is required.',
                    fault_code='INTERRUPTED_MOVEMENT',
                )
            resume_continuity = bool(
                self._resume_candidate
                and persisted_pending is None
                and expected_session is not None
                and session == expected_session
                and expected_transaction is not None
                and last == expected_transaction
                and motion == 'IDLE'
                and not safety['stop_latched']
                and not any(safety['open_inputs'].values())
                and not any(safety.get('close_inputs', {}).values())
                and self._resume_safety is not None
                and self._resume_safety.get('motion') == 'IDLE'
                and not self._resume_safety.get('stop_latched')
                and self._resume_safety.get('open_inputs') == safety['open_inputs']
                and self._resume_safety.get('close_inputs') == safety.get('close_inputs')
            )
            if not self._observe_endpoint_releases(safety, session):
                resume_continuity = False
                self._latch('Could not persist endpoint release; controller remains disarmed.',
                            fault_code='STATE_PERSISTENCE_FAILED')
            for station, is_open in safety['open_inputs'].items():
                qualified = (not self._unknown and not safety['stop_latched']
                             and not safety['limit_abort_latched']
                             and self._held_qualified_endpoint(station, session) == 'OPEN'
                             and not safety.get('close_inputs', {}).get(station))
                if is_open and not qualified:
                    reason = (
                        f'{station} OPEN limit input {self._limit_gpio(station)} is open; '
                        'target may be reached or the NC circuit may be broken.'
                    )
                    if not self._block_station_for_limit(station, reason, action='OPEN'):
                        self._unknown = True
                        self._fault_code = 'STATE_PERSISTENCE_FAILED'
                        self._recovery_reason = 'Could not persist limit status; controller remains disarmed.'
            for station, is_open in safety.get('close_inputs', {}).items():
                qualified = (not self._unknown and not safety['stop_latched']
                             and not safety['limit_abort_latched']
                             and self._held_qualified_endpoint(station, session) == 'CLOSE'
                             and not safety['open_inputs'].get(station))
                if is_open and not qualified:
                    reason = (
                        f'{station} CLOSE limit input is open; '
                        'target may be reached or the NC circuit may be broken.'
                    )
                    if not self._block_station_for_limit(station, reason, action='CLOSE'):
                        self._unknown = True
                        self._fault_code = 'STATE_PERSISTENCE_FAILED'
                        self._recovery_reason = 'Could not persist limit status; controller remains disarmed.'
            self._session_id = session
            self._next_transaction_id = last + 1
            state_persisted = self._persist_state(
                clean_shutdown=False,
                esp32_session=session,
                esp32_last_transaction=last,
                pending_movement=persisted_pending,
                unresolved_safety_fault=None if resume_continuity else self._state.get('unresolved_safety_fault'),
                last_resolved_fault=(self._state.get('unresolved_safety_fault') if resume_continuity
                                     else self._state.get('last_resolved_fault')),
            )
            if not state_persisted:
                self._latch(
                    'Persistent motor state could not be saved; controller remains disarmed.',
                    fault_code='STATE_PERSISTENCE_FAILED',
                )
                resume_continuity = False
            if resume_continuity:
                self._unknown = False
                self._fault_session_id = None
                self._recovery_reason = None
                self._fault_code = None
            self._resume_candidate = False
            self._resume_safety = None
            if self._unknown and self._fault_session_id is None:
                self._fault_session_id = session
            self._safety = safety
            self._health_checked_at = time.monotonic()
            if safety['stop_latched']:
                self._latch('Emergency stop circuit open or stop latched: STOP_LATCHED.')
            elif safety['limit_abort_latched']:
                self._latch(
                    'ESP32 reports a latched NC limit fault; safety recovery is required.',
                    fault_code='LIMIT_INPUT_OPEN',
                )
            elif motion != 'IDLE' or last >= MAX_TRANSACTION_ID:
                self._latch('ESP32 not safely idle or transaction IDs exhausted; safety recovery required.')
            self._communication_ready = True
            self._connection_state = 'connected'
            return True
        except Exception as error:
            if isinstance(error, _ProtocolError):
                self._latch(str(error))
            self._disconnect()
            logger.warning('motor_connection_retry reason=%s', error)
            return False

    def configure_speed(self, profile: str) -> bool:
        if profile not in MOTOR_SPEED_PROFILES:
            raise ValueError('Motor speed profile must be conservative, medium, or fast.')
        if not self._lock.acquire(blocking=False):
            raise RuntimeError('Controller is busy; motor speed was not changed.')
        try:
            if self._unknown or self._closed or not self._communication_ready:
                raise RuntimeError('Controller is disarmed or disconnected.')
            session = self._session_id
            if session is None:
                raise RuntimeError('No active ESP32 session.')
            port = self._serial
            previous_profile = self.speed_profile
            self.speed_profile = profile
            try:
                self._configure_speed_locked(port, session)
            except Exception:
                self.speed_profile = previous_profile
                raise
            return True
        finally:
            self._lock.release()

    def _configure_speed_locked(self, port, session: str) -> None:
        nonce = secrets.token_hex(8)
        self._write_frame(port, f'SPEED,2,{session},{self.speed_profile}\n'.encode('ascii'))
        deadline = time.monotonic() + self.response_timeout
        fields = self._decode_fields(self._read_frame(port, deadline))
        if fields != ['SPEED_ACK', '2', session, self.speed_profile]:
            raise _ProtocolError('Motor speed profile was not acknowledged by the ESP32.')

    def status_snapshot(self) -> dict:
        # Only publish cached state; HTTP status calls never wait for serial I/O.
        safety = self._safety if self._communication_ready else None
        snapshot = {
            'communication_ready': self._communication_ready,
            'safety_recovery_required': self._unknown,
            'recovery_reason': self._recovery_reason if self._unknown else None,
            'bench_mode': self.bench_mode,
            'speed_profile': self.speed_profile,
            'close_available': (
                self.bench_mode in ('bidirectional', 'four_limits')
                or (self.bench_mode == 'station2_relay_motion' and self.armed)
            ),
            'stop_latched': safety['stop_latched'] if safety else None,
            'open_inputs': dict(safety['open_inputs']) if safety else None,
            'physical_movement_verified': False,
            'fault_code': self._fault_code,
            'blocked_stations': dict(self._state.get('station_faults') or {}),
            'endpoint_stops': {
                station: endpoint for station in ('Station 1', 'Station 2')
                if (endpoint := self._qualified_endpoint(station, self._session_id)) is not None
            },
            'persistent_state': {
                'path': str(self.state_path),
                'load_status': self._startup_state_condition,
                'clean_shutdown': bool(self._state.get('clean_shutdown')),
                'esp32_session': self._state.get('esp32_session'),
                'esp32_last_transaction': self._state.get('esp32_last_transaction'),
                'last_completed_transaction': self._state.get('last_completed_transaction'),
                'pending_movement': self._state.get('pending_movement'),
                'station_positions': dict(self._state.get('station_positions') or {}),
                'blocked_stations': dict(self._state.get('station_faults') or {}),
                'unresolved_safety_fault': self._state.get('unresolved_safety_fault'),
            },
        }
        if self.bench_mode == 'station2_relay':
            snapshot.update(
                active_stations=['Station 2'],
                relay_commissioned=False,
                safety_recovery_required=True,
                recovery_reason=RELAY_STAGE_INHIBIT,
            )
        if self.bench_mode == 'station2_relay_motion':
            snapshot.update(
                active_stations=['Station 2'],
                relay_commissioned=relay_motion_confirmed(),
            )
        if self.bench_mode in ('four_limits', 'station2_relay', 'station2_relay_motion'):
            snapshot['close_inputs'] = dict(safety['close_inputs']) if safety else None
            snapshot['limit_abort_latched'] = safety['limit_abort_latched'] if safety else None
        return snapshot

    def command(self, station: str, action: str, *, deadline: float | None = None) -> MotorCommandResult:
        command = self._resolve_command(station, action)
        normalized_action = action.strip().upper()
        if self.bench_mode == 'station2_relay':
            reason = (
                'Station 1 is disabled in Station 2 relay mode.'
                if station != 'Station 2' else RELAY_STAGE_INHIBIT
            )
            return self._result(
                station, normalized_action, command, MotorOutcome.REJECTED, error=reason,
            )
        if self.bench_mode == 'station2_relay_motion' and (
            station != 'Station 2' or not relay_motion_confirmed()
        ):
            return self._result(
                station,
                normalized_action,
                command,
                MotorOutcome.REJECTED,
                error='Relay motion is not authorized for this station.',
            )
        if normalized_action == 'CLOSE' and self.bench_mode == 'open_only':
            return self._result(station, normalized_action, '', MotorOutcome.REJECTED, error=CLOSE_UNAVAILABLE)
        if deadline is None:
            deadline = time.monotonic() + OPEN_PRECHECK_SECONDS
        if time.monotonic() >= deadline:
            return self._result(station, normalized_action, command, MotorOutcome.REJECTED, error=OPEN_REQUEST_EXPIRED)
        if not self._lock.acquire(blocking=False):
            return MotorCommandResult(
                station, normalized_action, command, MotorOutcome.BUSY,
                error='Another motor request is in progress.',
            )

        try:
            transaction_id = self._next_transaction_id
            write_started = False
            command_transmitted = False
            if self._unknown or self._closed:
                return self._result(
                    station, normalized_action, command, MotorOutcome.UNCERTAIN,
                    command_transmitted=False,
                    error=self._recovery_reason or 'Explicit operator recovery is required.',
                )
            station_fault = (self._state.get('station_faults') or {}).get(station)
            if station_fault:
                return self._result(
                    station, normalized_action, command, MotorOutcome.REJECTED,
                    command_transmitted=False,
                    error=station_fault.get('reason') or 'Station limit fault requires supervised inspection.',
                )
            if transaction_id > MAX_TRANSACTION_ID:
                self._latch('Transaction ID space exhausted; safety recovery required.')
                return self._result(
                    station, normalized_action, command, MotorOutcome.UNCERTAIN,
                    error='Transaction ID space exhausted for this controller instance.',
                )

            responses: list[str] = []
            try:
                serial_port = self._serial
                if not self._communication_ready or serial_port is None or not serial_port.is_open:
                    raise _ProtocolError('Serial connection is unavailable; operator recovery is required.')
                now = time.monotonic()
                if self._health_checked_at is None or now - self._health_checked_at >= HEALTH_MAX_AGE_SECONDS:
                    return self._result(station, normalized_action, command, MotorOutcome.REJECTED,
                                        error='Controller health is stale. No command was sent.')
                self._ensure_no_pending_input(serial_port)
                # A bounded, single status check catches input changes since the worker poll.
                # OPEN never opens a port or performs a HELLO handshake.
                status_deadline = now + min(self.response_timeout, OPEN_PRECHECK_SECONDS)
                safety = self._read_safety(serial_port, self._session_id, deadline=min(deadline, status_deadline))
                self._safety = safety
                if safety['stop_latched']:
                    self._latch_stop('Emergency stop circuit open or stop latched: STOP_LATCHED.')
                    return self._result(station, normalized_action, command, MotorOutcome.REJECTED,
                                        error=self._recovery_reason)
                if safety['limit_abort_latched']:
                    self._latch(
                        'ESP32 reports a latched NC limit fault; safety recovery is required.',
                        fault_code='LIMIT_INPUT_OPEN',
                    )
                    return self._result(station, normalized_action, command, MotorOutcome.REJECTED,
                                        error=self._recovery_reason)
                if safety['motion'] != 'IDLE' or safety['last_transaction'] != transaction_id - 1:
                    raise _ProtocolError('ESP32 motion or transaction history changed; operator recovery is required.')
                if not self._observe_endpoint_releases(safety, self._session_id):
                    self._latch('Could not persist endpoint release; controller remains disarmed.',
                                fault_code='STATE_PERSISTENCE_FAILED')
                    return self._result(station, normalized_action, command, MotorOutcome.REJECTED,
                                        error=self._recovery_reason)
                endpoint = self._qualified_endpoint(station, self._session_id)
                if endpoint is not None:
                    held_endpoint = self._held_qualified_endpoint(station, self._session_id)
                    for direction, inputs in (('OPEN', safety['open_inputs']),
                                              ('CLOSE', safety.get('close_inputs', {}))):
                        if inputs.get(station) and direction != held_endpoint:
                            reason = f'{station} {direction} limit input opened unexpectedly after an endpoint stop; inspect the NC circuit.'
                            if not self._block_station_for_limit(station, reason, action=direction):
                                self._latch('Could not persist limit status; controller remains disarmed.',
                                            fault_code='STATE_PERSISTENCE_FAILED')
                            return self._result(station, normalized_action, command, MotorOutcome.REJECTED,
                                                error=self._recovery_reason if self._unknown else reason)
                if endpoint is not None and (
                    endpoint == normalized_action
                    or safety['open_inputs'][station]
                    or safety.get('close_inputs', {}).get(station)
                ):
                    return self._result(
                        station, normalized_action, command, MotorOutcome.REJECTED,
                        error='ENDPOINT_REVERSE_REQUIRED: release both station limits and select the opposite direction.',
                    )
                if self.bench_mode == 'station2_relay_motion' and (
                    any(safety['open_inputs'].values())
                    or any(safety.get('close_inputs', {}).values())
                ):
                    self._latch(
                        'Station 2 limit circuit open; inspect before recovery.',
                        fault_code='LIMIT_INPUT_OPEN',
                    )
                    return self._result(
                        station,
                        normalized_action,
                        command,
                        MotorOutcome.REJECTED,
                        error=self._recovery_reason,
                    )
                target_inputs = safety['open_inputs'] if normalized_action == 'OPEN' else safety.get('close_inputs')
                if target_inputs and target_inputs[station]:
                    if self.bench_mode == 'four_limits':
                        return self._result(
                            station, normalized_action, command, MotorOutcome.REJECTED,
                            error='TARGET_LIMIT_ACTIVE: target endpoint input is open; no command was sent.',
                        )
                    reason = (
                        f'{station} {normalized_action} limit input is open; '
                        'target may be reached or the NC circuit may be broken.'
                    )
                    if self.bench_mode == 'open_only':
                        reason = (
                            f'{station} OPEN limit input {self._limit_gpio(station)} is open; '
                            'target may be reached or the NC circuit may be broken.'
                        )
                    if not self._block_station_for_limit(station, reason, action=normalized_action):
                        self._unknown = True
                        self._fault_code = 'STATE_PERSISTENCE_FAILED'
                        self._recovery_reason = 'Could not persist limit status; controller remains disarmed.'
                    return self._result(station, normalized_action, command, MotorOutcome.REJECTED,
                                        error=reason)

                self._ensure_no_pending_input(serial_port)
                frame = f'CMD,2,{self._session_id},{transaction_id},{command}\n'.encode('ascii')
                pending_record = {
                    'station': station,
                    'action': normalized_action,
                    'transaction_id': transaction_id,
                    'esp32_session': self._session_id,
                }
                if not self._persist_state(pending_movement=pending_record, clean_shutdown=False):
                    self._unknown = True
                    self._fault_code = 'STATE_PERSISTENCE_FAILED'
                    self._recovery_reason = 'Persistent motor state could not be saved; no command was sent.'
                    return self._result(
                        station, normalized_action, command, MotorOutcome.UNCERTAIN,
                        command_transmitted=False,
                        error=self._recovery_reason,
                    )
                write_started = True
                self._write_frame(serial_port, frame, deadline=min(deadline, status_deadline))
                command_transmitted = True
                self._next_transaction_id += 1
                outcome = self._read_transaction_responses(
                    serial_port, self._session_id, transaction_id, command, responses,
                    station=station,
                )
                if outcome == MotorOutcome.COMPLETED:
                    endpoints = dict(self._state.get('endpoint_stops') or {})
                    endpoints.pop(station, None)
                    persisted = self._persist_state(
                        endpoint_stops=endpoints,
                        last_completed_transaction=transaction_id,
                        esp32_last_transaction=transaction_id,
                        pending_movement=None,
                        clean_shutdown=False,
                    )
                elif outcome in (MotorOutcome.REJECTED, MotorOutcome.BUSY):
                    persisted = self._persist_state(
                        esp32_last_transaction=transaction_id,
                        pending_movement=None,
                    )
                elif outcome == MotorOutcome.UNCERTAIN:
                    movement_state = self._state.get('pending_movement') or {}
                    station_state = (self._state.get('station_faults') or {}).get(station) or {}
                    position_state = (self._state.get('station_positions') or {}).get(station) or {}
                    persisted = bool(
                        (
                            movement_state.get('transaction_id') == transaction_id
                            or station_state.get('transaction_id') == transaction_id
                            or position_state.get('transaction_id') == transaction_id
                        )
                        and self._state.get('esp32_last_transaction') == transaction_id
                    )
                else:
                    persisted = False
                if not persisted:
                    self._unknown = True
                    self._fault_code = 'STATE_PERSISTENCE_FAILED'
                    self._recovery_reason = 'Motor response received but transaction state could not be saved; operator safety review is required.'
                    outcome = MotorOutcome.UNCERTAIN
                return self._result(
                    station, normalized_action, command, outcome,
                    transaction_id=transaction_id, responses=responses,
                    command_transmitted=True,
                    error=self._recovery_reason if self._unknown else (
                        (self._state.get('station_faults') or {}).get(station, {}).get('reason')
                        if outcome == MotorOutcome.UNCERTAIN else
                        responses[-1].split(',')[-1] if outcome == MotorOutcome.REJECTED else None),
                )
            except _RequestExpired:
                reason = OPEN_REQUEST_EXPIRED if time.monotonic() >= deadline else OPEN_STATUS_EXPIRED
                if write_started and not command_transmitted:
                    if not self._persist_state(pending_movement=None):
                        self._unknown = True
                        self._fault_code = 'STATE_PERSISTENCE_FAILED'
                        self._recovery_reason = 'Request expired before transmission and pending-state cleanup could not be saved.'
                        return self._result(
                            station, normalized_action, command, MotorOutcome.UNCERTAIN,
                            command_transmitted=False,
                            error=self._recovery_reason,
                        )
                return self._result(station, normalized_action, command, MotorOutcome.REJECTED, error=reason)
            except Exception as error:
                if write_started:
                    self._persist_state(pending_movement={
                        'station': station,
                        'action': normalized_action,
                        'transaction_id': transaction_id,
                        'esp32_session': self._session_id,
                        'outcome': 'uncertain',
                    })
                self._latch(str(error) or 'Interrupted movement; safety recovery required.', fault_code='SERIAL_OR_MOVEMENT_INTERRUPTED')
                self._disconnect()
                return self._result(
                    station, normalized_action, command, MotorOutcome.UNCERTAIN,
                    transaction_id=transaction_id if write_started else None,
                    responses=responses,
                    command_transmitted=(
                        None if write_started and not command_transmitted else command_transmitted
                    ),
                    error=str(error) or 'Serial command outcome is unknown.',
                )
        finally:
            self._lock.release()

    def recover(
        self,
        *,
        operator_confirmed_driver_power_isolated: bool = False,
        operator_confirmed_stationary: bool = False,
        operator_confirmed_esp32_power_cycled: bool = False,
    ) -> bool:
        """Reconnect without movement after explicit operator safety confirmation.

        This is process-local only. A restarted process has no transaction
        journal and therefore requires this full physical recovery procedure;
        this method cannot reconcile prior movement or prove position.
        """
        if self.bench_mode == 'station2_relay' or (
            self.bench_mode == 'station2_relay_motion' and not relay_motion_confirmed()
        ):
            logger.warning('motor_serial_recovery_refused reason=relay_migration_not_commissioned')
            return False
        if (
            operator_confirmed_driver_power_isolated is not True
            or operator_confirmed_stationary is not True
            or operator_confirmed_esp32_power_cycled is not True
        ):
            logger.warning('motor_serial_recovery_refused reason=operator_confirmations_incomplete')
            return False
        if not self._lock.acquire(blocking=False):
            logger.warning('motor_serial_recovery_refused reason=controller_busy')
            return False

        try:
            if not self._unknown or self._closed:
                logger.warning(
                    'motor_serial_recovery_refused reason=controller_not_recoverable closed=%s',
                    self._closed,
                )
                return False
            previous_session_id = self._fault_session_id or self._session_id
            try:
                if self._session_id is not None or self._fault_session_id is not None:
                    self._disconnect()
                serial_port = self._get_serial()
                new_session_id, last_transaction_id, device_state = self._handshake(serial_port)
                safety = self._read_safety(serial_port, new_session_id)
                if (safety['motion'] != device_state or safety['last_transaction'] != last_transaction_id
                    or safety['stop_latched'] or safety['limit_abort_latched']
                    or any(safety['open_inputs'].values())
                    or any(safety.get('close_inputs', {}).values())):
                    raise _ProtocolError('Safety inputs are not healthy; recovery remains locked.')
                if device_state != 'IDLE':
                    raise _ProtocolError('ESP32 is not idle; recovery remains locked.')
                if previous_session_id is not None and new_session_id == previous_session_id:
                    raise _ProtocolError('Recovery requires a new ESP32 session ID.')
                if last_transaction_id != 0:
                    raise _ProtocolError('Recovery requires a fresh ESP32 boot with zero prior transactions.')
                if not self._persist_state(
                    clean_shutdown=False,
                    esp32_session=new_session_id,
                    esp32_last_transaction=last_transaction_id,
                    pending_movement=None,
                    station_faults={},
                    endpoint_stops={},
                    unresolved_safety_fault=None,
                ):
                    raise _ProtocolError('Persistent motor state could not be saved; controller remains disarmed.')
                if self.bench_mode == 'station2_relay_motion':
                    nonce = secrets.token_hex(8)
                    arm_deadline = time.monotonic() + self.response_timeout
                    try:
                        self._write_frame(
                            serial_port,
                            f'ARM,2,{new_session_id},{nonce}\n'.encode('ascii'),
                            deadline=arm_deadline,
                        )
                        if self._decode_fields(self._read_frame(serial_port, arm_deadline)) != [
                            'ARMED', '2', new_session_id, nonce,
                        ]:
                            raise _ProtocolError('ESP32 refused or did not correlate authorization.')
                    except Exception:
                        try:
                            disarm_deadline = time.monotonic() + min(self.response_timeout, 0.5)
                            self._write_frame(
                                serial_port,
                                f'DISARM,2,{new_session_id},{secrets.token_hex(8)}\n'.encode('ascii'),
                                deadline=disarm_deadline,
                            )
                        except Exception:
                            pass
                        self._latch(
                            'Relay authorization failed; fresh operator recovery required.',
                            fault_code='RELAY_ARM_FAILED',
                        )
                        raise
            except Exception as error:
                self._unknown = True
                self._disconnect()
                logger.exception(
                    'motor_serial_recovery_failed error_type=%s reason=%s',
                    type(error).__name__,
                    error,
                )
                return False

            self._session_id = new_session_id
            self._next_transaction_id = last_transaction_id + 1
            self._unknown = False
            self._fault_session_id = None
            self._recovery_reason = None
            self._fault_code = None
            self._safety = safety
            self._health_checked_at = time.monotonic()
            self._communication_ready = True
            self._connection_state = 'connected'
            return True
        finally:
            self._lock.release()

    def close(self) -> None:
        self._stop.set()
        if self._worker is not None and self._worker is not threading.current_thread():
            self._worker.join(timeout=DEFAULT_HANDSHAKE_ATTEMPTS * self.response_timeout + 3)
        with self._lock:
            clean = (
                not self._unknown
                and self._state.get('pending_movement') is None
                and self._state.get('unresolved_safety_fault') is None
            )
            self._persist_state(
                clean_shutdown=clean,
                esp32_session=self._session_id,
            )
            self._closed = True
            self._disconnect(intentional=True)

    @property
    def connection_status(self) -> str:
        if self._closed:
            return 'closed'
        return self._connection_state

    @property
    def armed(self) -> bool:
        return (
            self.bench_mode != 'station2_relay'
            and (self.bench_mode != 'station2_relay_motion' or relay_motion_confirmed())
            and not self._unknown
            and not self._closed
            and self._communication_ready
        )

    def _get_serial(self):
        if self._serial is not None:
            return self._serial
        if self._serial_factory is None:
            import serial

            factory = serial.Serial
        else:
            factory = self._serial_factory

        port = factory(port=None, baudrate=self.baud_rate, timeout=self.response_timeout)
        try:
            port.write_timeout = self.response_timeout
            if os.name == 'posix':
                port.exclusive = True
            port.dtr = False
            port.rts = False
            port.port = self.device
            logger.info(
                'motor_serial_connection status=connecting device=%s baud_rate=%s',
                os.path.basename(self.device),
                self.baud_rate,
            )
            port.open()
            if self._serial_factory is None:
                # Allow ESP32-S3 ROM startup output to finish before HELLO.
                time.sleep(1.0)
                port.reset_input_buffer()
        except Exception:
            try:
                port.close()
            except Exception:
                pass
            logger.exception(
                'motor_serial_connection status=failed device=%s',
                os.path.basename(self.device),
            )
            raise
        self._serial = port
        logger.info(
            'motor_serial_connection status=connected device=%s',
            os.path.basename(self.device),
        )
        return port

    def _handshake(self, serial_port, *, attempts: int = 1) -> tuple[str, int, str]:
        for _ in range(attempts):
            nonce = secrets.token_hex(8)
            self._write_frame(serial_port, f'HELLO,2,{nonce}\n'.encode('ascii'))
            deadline = time.monotonic() + self.response_timeout
            try:
                raw = self._read_frame(serial_port, deadline)
            except TimeoutError:
                continue

            fields = self._decode_fields(raw)
            if len(fields) != 6 or fields[:2] != ['READY', '2']:
                raise _ProtocolError('Expected READY,2,<session>,<nonce>,<last_transaction>,<state>.')
            session_id, echoed_nonce, last_transaction_text, device_state = fields[2:]
            if not SESSION_PATTERN.fullmatch(session_id) or not NONCE_PATTERN.fullmatch(echoed_nonce):
                raise _ProtocolError('READY contains an invalid session ID or nonce.')
            if echoed_nonce != nonce:
                raise _ProtocolError('READY nonce does not match this handshake.')
            if not TRANSACTION_PATTERN.fullmatch(last_transaction_text) and last_transaction_text != '0':
                raise _ProtocolError('READY transaction high-water mark is malformed.')
            if device_state not in ('IDLE', 'MOVING', 'DRAINING'):
                raise _ProtocolError('READY motor state is invalid.')
            if int(last_transaction_text) > MAX_TRANSACTION_ID:
                raise _ProtocolError('READY transaction high-water mark is out of range.')
            return session_id, int(last_transaction_text), device_state
        raise TimeoutError('Timed out waiting for a correlated V2 READY response.')

    def _read_transaction_responses(
        self,
        serial_port,
        session_id: str,
        transaction_id: int,
        command: str,
        responses: list[str],
        *,
        station: str | None = None,
    ) -> MotorOutcome:
        expected_statuses = ('ACCEPTED', 'BUSY', 'DONE')
        deadline = time.monotonic() + self.response_timeout
        expected_index = 0

        heartbeat_sent_at = 0.0
        while expected_index < len(expected_statuses):
            if time.monotonic() >= deadline:
                raise TimeoutError('Timed out waiting for ESP32 response.')
            now = time.monotonic()
            if expected_index >= 1 and now - heartbeat_sent_at >= 0.250:
                nonce = secrets.token_hex(8)
                try:
                    self._write_frame(serial_port, f'PING,2,{nonce}\n'.encode('ascii'), deadline=deadline)
                    heartbeat_sent_at = now
                except TimeoutError:
                    raise
            try:
                raw = self._read_frame(serial_port, min(deadline, time.monotonic() + 0.250))
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Timed out waiting for ESP32 response.')
                continue
            fields = self._decode_fields(raw)
            if len(fields) >= 2 and fields[:2] == ['PONG', '2']:
                continue
            if fields[:2] == ['ERR', '2']:
                raise _ProtocolError('ESP32 reported a protocol error during a command.')
            if len(fields) not in (6, 7) or fields[:2] != ['RSP', '2']:
                raise _ProtocolError('Unexpected frame while waiting for command response.')

            _, _, response_session, response_transaction, status, response_command = fields[:6]
            if response_session != session_id:
                raise _ProtocolError('Response belongs to a different ESP32 session.')
            if not TRANSACTION_PATTERN.fullmatch(response_transaction):
                raise _ProtocolError('Response transaction ID is malformed.')
            if int(response_transaction) != transaction_id or response_command != command:
                raise _ProtocolError('Response does not match the active transaction.')

            if status == 'REJECTED':
                if expected_index != 0 or len(fields) != 7 or fields[6] not in VALID_REASONS:
                    raise _ProtocolError('REJECTED is malformed or arrived after acceptance.')
                responses.append(raw.decode('ascii').rstrip('\n'))
                if fields[6] == 'BUSY':
                    return MotorOutcome.BUSY
                if fields[6] in ('BAD_COMMAND', 'BENCH_OPEN_ONLY', 'TARGET_LIMIT_ACTIVE',
                                 'ENDPOINT_REVERSE_REQUIRED'):
                    return MotorOutcome.REJECTED
                if fields[6] == 'STOP_LATCHED':
                    self._latch_stop('Emergency stop circuit open or stop latched: STOP_LATCHED.')
                    return MotorOutcome.REJECTED
                raise _ProtocolError(f'Unexpected ESP32 rejection: {fields[6]}.')

            if status == 'ABORTED':
                if expected_index != 2 or len(fields) != 7 or fields[6] not in (
                    'STOP_LATCHED', 'LIMIT_INPUT_OPEN', 'TARGET_LIMIT_OPEN', 'MOTION_TIMEOUT',
                    'COMMUNICATION_LOST', 'TRAVEL_LIMIT_REACHED'
                ):
                    raise _ProtocolError('Malformed or out-of-order safety abort.')
                responses.append(raw.decode('ascii').rstrip('\n'))
                if fields[6] in ('MOTION_TIMEOUT', 'COMMUNICATION_LOST', 'TRAVEL_LIMIT_REACHED'):
                    fault_details = {
                        'MOTION_TIMEOUT': ('MOTOR_MOVEMENT_TIMEOUT', 'ESP32 movement timed out'),
                        'COMMUNICATION_LOST': ('COMMUNICATION_LOST', 'ESP32 communication watchdog expired'),
                        'TRAVEL_LIMIT_REACHED': ('MOTOR_TRAVEL_LIMIT', 'ESP32 maximum travel bound reached'),
                    }
                    fault_code, summary = fault_details[fields[6]]
                    reason = (
                        f'{summary}; physical position is unknown and '
                        'operator safety recovery is required.'
                    )
                    self._latch(reason, fault_code=fault_code)
                    positions = dict(self._state.get('station_positions') or {})
                    positions[station or 'unknown station'] = {
                        'status': 'unknown',
                        'reason': reason,
                        'transaction_id': transaction_id,
                        'esp32_session': session_id,
                    }
                    persisted = self._persist_state(
                        station_positions=positions,
                        esp32_last_transaction=transaction_id,
                        pending_movement={
                            'station': station or 'unknown station',
                            'action': self._action_for_command(command),
                            'transaction_id': transaction_id,
                            'esp32_session': session_id,
                            'outcome': f'aborted_{fields[6].lower()}',
                        },
                    )
                    if not persisted:
                        self._latch(
                            'Movement timed out and persistent transaction state could not be saved.',
                            fault_code='STATE_PERSISTENCE_FAILED',
                        )
                    return MotorOutcome.UNCERTAIN
                if fields[6] == 'TARGET_LIMIT_OPEN':
                    if self.bench_mode != 'four_limits' or station is None:
                        raise _ProtocolError('Unexpected target limit response outside four-limit mode.')
                    safety = self._read_safety(serial_port, session_id)
                    self._safety = safety
                    self._health_checked_at = time.monotonic()
                    target_inputs = safety['open_inputs'] if command in ('1', '3') else safety.get('close_inputs', {})
                    if (safety['stop_latched'] or safety['limit_abort_latched']
                            or safety['motion'] != 'IDLE'
                            or safety['last_transaction'] != transaction_id
                            or not target_inputs.get(station, False)):
                        raise _ProtocolError('Endpoint stop status is inconsistent or the target input is not active.')
                    reason = (
                        f'Movement stopped at the reported {station} {self._action_for_command(command)} limit; '
                        'physical position remains unverified.'
                    )
                    positions = dict(self._state.get('station_positions') or {})
                    positions[station] = {
                        'status': 'unknown',
                        'reason': reason,
                        'transaction_id': transaction_id,
                        'esp32_session': session_id,
                    }
                    endpoints = dict(self._state.get('endpoint_stops') or {})
                    endpoints[station] = {
                        'action': self._action_for_command(command),
                        'esp32_session': session_id,
                        'transaction_id': transaction_id,
                        'release_observed': False,
                    }
                    if not self._persist_state(
                        station_positions=positions,
                        endpoint_stops=endpoints,
                        esp32_last_transaction=transaction_id,
                        pending_movement=None,
                    ):
                        self._latch('Could not persist endpoint stop; controller remains disarmed.',
                                    fault_code='STATE_PERSISTENCE_FAILED')
                    return MotorOutcome.UNCERTAIN
                limit_label = {
                    '1': 'Station 1 OPEN limit (GPIO15)',
                    '2': 'Station 1 CLOSE limit',
                    '3': 'Station 2 OPEN limit (GPIO17)',
                    '4': 'Station 2 CLOSE limit',
                }.get(command)
                reason = (
                    f'Movement aborted: {fields[6]} at {limit_label}; this station is blocked because the target may be reached or the NC circuit may be broken.'
                    if fields[6] == 'LIMIT_INPUT_OPEN' and limit_label
                    else f'Movement aborted: {fields[6]}; safety recovery required.'
                )
                if fields[6] == 'STOP_LATCHED':
                    self._latch_stop(reason)
                    persisted = self._persist_state(
                        esp32_last_transaction=transaction_id,
                        pending_movement={
                            'station': station or 'unknown station',
                            'action': 'OPEN',
                            'transaction_id': transaction_id,
                            'esp32_session': session_id,
                            'outcome': 'aborted_stop_latched',
                        },
                    )
                    if not persisted:
                        self._unknown = True
                        self._fault_code = 'STATE_PERSISTENCE_FAILED'
                        self._recovery_reason = 'Emergency stop occurred and transaction state could not be saved.'
                else:
                    if station is None or not self._block_station_for_limit(
                        station,
                        reason,
                        transaction_id=transaction_id,
                        session_id=session_id,
                        action=self._action_for_command(command),
                    ):
                        self._latch('Could not persist limit abort; controller remains disarmed.', fault_code='STATE_PERSISTENCE_FAILED')
                return MotorOutcome.UNCERTAIN
            if len(fields) != 6 or status != expected_statuses[expected_index]:
                raise _ProtocolError('Response status is invalid or out of order.')
            responses.append(raw.decode('ascii').rstrip('\n'))
            expected_index += 1

        return MotorOutcome.COMPLETED

    def _read_frame(self, serial_port, deadline: float) -> bytes:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Timed out waiting for ESP32 response.')
        serial_port.timeout = remaining
        raw = serial_port.read_until(b'\n', size=MAX_FRAME_BYTES + 1)
        if not raw or time.monotonic() >= deadline:
            raise TimeoutError('Timed out waiting for ESP32 response.')
        if len(raw) > MAX_FRAME_BYTES:
            raise _ProtocolError('ESP32 frame exceeds the maximum frame length.')
        if not raw.endswith(b'\n'):
            raise _ProtocolError('ESP32 frame is partial or missing LF termination.')
        return raw

    @staticmethod
    def _ensure_no_pending_input(serial_port) -> None:
        if int(serial_port.in_waiting) != 0:
            raise _ProtocolError('Unsolicited serial input is pending before command transmission.')

    @staticmethod
    def _decode_fields(raw: bytes) -> list[str]:
        if len(raw) > MAX_FRAME_BYTES or not raw.endswith(b'\n') or b'\r' in raw:
            raise _ProtocolError('Frame violates V2 length or LF framing rules.')
        try:
            text = raw[:-1].decode('ascii')
        except UnicodeDecodeError as error:
            raise _ProtocolError('Frame contains non-ASCII bytes.') from error
        fields = text.split(',')
        if any(not field for field in fields):
            raise _ProtocolError('Frame contains an empty field.')
        return fields

    @staticmethod
    def _write_frame(serial_port, frame: bytes, *, deadline: float | None = None) -> None:
        if len(frame) > MAX_FRAME_BYTES or not frame.endswith(b'\n') or b'\r' in frame:
            raise _ProtocolError('Refusing to write an invalid V2 frame.')
        if deadline is None:
            written = serial_port.write(frame)
        else:
            previous_timeout = serial_port.write_timeout
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _RequestExpired(OPEN_REQUEST_EXPIRED)
            try:
                serial_port.write_timeout = remaining if previous_timeout is None else min(remaining, previous_timeout)
                if time.monotonic() >= deadline:
                    raise _RequestExpired(OPEN_REQUEST_EXPIRED)
                written = serial_port.write(frame)
            finally:
                serial_port.write_timeout = previous_timeout
        if written != len(frame):
            raise OSError('Serial write was incomplete; command will not be retried.')
        # Reading the correlated response confirms delivery without a separate
        # blocking terminal drain that can outlive the configured write timeout.

    def _result(
        self,
        station: str,
        action: str,
        command: str,
        outcome: MotorOutcome,
        *,
        transaction_id: int | None = None,
        command_transmitted: bool | None = False,
        responses: list[str] | tuple[str, ...] = (),
        error: str | None = None,
    ) -> MotorCommandResult:
        return MotorCommandResult(
            station=station,
            action=action,
            command=command,
            outcome=outcome,
            session_id=self._session_id,
            transaction_id=transaction_id,
            command_transmitted=command_transmitted,
            responses=tuple(responses),
            error=error,
        )

    @staticmethod
    def _resolve_command(station: str, action: str) -> str:
        if not isinstance(station, str) or not isinstance(action, str):
            raise ValueError('Station and action must be strings.')
        normalized_action = action.strip().upper()
        if station not in ('Station 1', 'Station 2') or normalized_action not in ('OPEN', 'CLOSE'):
            raise ValueError('Station must be Station 1 or Station 2 and action must be OPEN or CLOSE.')
        return COMMANDS[(station, normalized_action)]
