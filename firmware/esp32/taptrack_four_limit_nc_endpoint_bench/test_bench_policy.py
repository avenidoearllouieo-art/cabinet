"""Deterministic policy simulation for the unloaded four-limit bench firmware.

This model does not emulate ESP32 electrical timing or substitute for hardware
verification. The Arduino build validates compilation; these tests exercise the
protocol/safety policy and pin contract without serial, network, or cabinet APIs.
"""

from pathlib import Path
import unittest


SKETCH = Path(__file__).with_name("taptrack_four_limit_nc_endpoint_bench.ino")
COMMANDS = {
    "1": ("Station 1", "OPEN", "GPIO4", "GPIO5", "S1_OPEN"),
    "2": ("Station 1", "CLOSE", "GPIO4", "GPIO5", "S1_CLOSE"),
    "3": ("Station 2", "OPEN", "GPIO6", "GPIO7", "S2_OPEN"),
    "4": ("Station 2", "CLOSE", "GPIO6", "GPIO7", "S2_CLOSE"),
}
REVERSE = {"1": "2", "2": "1", "3": "4", "4": "3"}
STATION_INPUTS = {
    "Station 1": ("S1_OPEN", "S1_CLOSE"),
    "Station 2": ("S2_OPEN", "S2_CLOSE"),
}


class BenchPolicyModel:
    """Small deterministic model of the candidate's documented policy."""

    CONSERVATIVE_HALF_PERIOD_US = 1000
    MEDIUM_HALF_PERIOD_US = 750
    FAST_HALF_PERIOD_US = 500
    RAMP_PULSES = 200
    MAX_TRAVEL_STEPS = 10000
    COMMUNICATION_WATCHDOG_MS = 750
    ENDPOINT_STABLE_MS = 20
    QUALIFY_TIMEOUT_MS = 300
    RELEASE_STABLE_MS = 20
    DRAIN_MS = 100
    MAX_MOTION_MS = 10000

    def __init__(self):
        self.session = "0123456789abcdef"
        self.last_transaction = 0
        self.state = "IDLE"
        self.inputs = {name: False for pair in STATION_INPUTS.values() for name in pair}
        self.stop_open = False
        self.stop_latched = False
        self.limit_abort_latched = False
        self.endpoint_stop = {"Station 1": None, "Station 2": None}
        self.endpoint_released_at = {"Station 1": None, "Station 2": None}
        self.active_command = None
        self.baseline = dict(self.inputs)
        self.time_ms = 0
        self.step_high = False
        self.step_edges = 0
        self.pulses = 0
        self.next_edge_ms = 0
        self.profile = "conservative"
        self.selected_half_period_us = self.CONSERVATIVE_HALF_PERIOD_US
        self.watchdog_enabled = True
        self.last_host_activity_ms = 0
        self.motion_started_ms = None
        self.step_service_enabled = True
        self.target_open_since = None
        self.qualify_started = None
        self.drain_started = None
        self.final_reason = None
        self.responses = []
        self.position_status = "unknown"

    def _conflict(self, station):
        first, second = STATION_INPUTS[station]
        return self.inputs[first] and self.inputs[second]

    def _abort(self, reason, *, latched):
        self.step_high = False
        self.steps_remaining = 0
        self.final_reason = reason
        self.limit_abort_latched |= latched
        self.state = "DRAINING"
        self.drain_started = self.time_ms

    def command(self, session, transaction, command):
        if command not in COMMANDS:
            return "BAD_COMMAND"
        if session != self.session:
            return "STALE_SESSION"
        if transaction <= self.last_transaction:
            return "DUPLICATE_TRANSACTION" if transaction == self.last_transaction else "STALE_TRANSACTION"
        self.last_transaction = transaction
        if self.state != "IDLE":
            return "BUSY"
        if self.stop_latched:
            return "STOP_LATCHED"
        if self.limit_abort_latched:
            return "STOP_LATCHED"

        station, action, _, _, target = COMMANDS[command]
        if self._conflict(station):
            self.limit_abort_latched = True
            return "TARGET_LIMIT_ACTIVE"

        previous_endpoint = self.endpoint_stop[station]
        if previous_endpoint is not None:
            if command != REVERSE[previous_endpoint]:
                return "ENDPOINT_REVERSE_REQUIRED"
            if self.inputs[COMMANDS[previous_endpoint][4]]:
                return "ENDPOINT_REVERSE_REQUIRED"
            released_at = self.endpoint_released_at[station]
            if released_at is None or self.time_ms - released_at < self.RELEASE_STABLE_MS:
                return "ENDPOINT_REVERSE_REQUIRED"
            self.endpoint_stop[station] = None
            self.endpoint_released_at[station] = None
        if self.inputs[target]:
            return "TARGET_LIMIT_ACTIVE"

        self.active_command = command
        self.baseline = dict(self.inputs)
        self.state = "MOVING"
        self.motion_started_ms = self.time_ms
        self.pulses = 0
        self.step_high = False
        self.final_reason = None
        self.next_edge_ms = self.time_ms
        self.last_host_activity_ms = self.time_ms
        self.responses.extend(("ACCEPTED", "BUSY"))
        return "ACCEPTED"

    def _unexpected_new_input(self, target):
        return any(
            active and not self.baseline[name] and name != target
            for name, active in self.inputs.items()
        )

    def _service_safety(self):
        if self.stop_open:
            self.stop_latched = True
        if self.stop_latched:
            if self.state != "IDLE" and self.final_reason != "STOP_LATCHED":
                self._abort("STOP_LATCHED", latched=False)
            return

        station, _, _, _, target = COMMANDS[self.active_command] if self.active_command else (None, None, None, None, None)
        if any(self._conflict(name) for name in STATION_INPUTS):
            if self.state == "IDLE":
                self.limit_abort_latched = True
            elif self.final_reason != "LIMIT_INPUT_OPEN":
                self._abort("LIMIT_INPUT_OPEN", latched=True)
            return

        if self.state == "IDLE":
            for name, endpoint in self.endpoint_stop.items():
                if endpoint is None:
                    continue
                if self.inputs[COMMANDS[endpoint][4]]:
                    self.endpoint_released_at[name] = None
                elif self.endpoint_released_at[name] is None:
                    self.endpoint_released_at[name] = self.time_ms
            return

        if self.state not in ("MOVING", "QUALIFYING"):
            return
        if self.watchdog_enabled and self.time_ms - self.last_host_activity_ms >= self.COMMUNICATION_WATCHDOG_MS:
            self._abort("COMMUNICATION_LOST", latched=True)
            return
        if self._unexpected_new_input(target):
            if self.final_reason != "LIMIT_INPUT_OPEN":
                self._abort("LIMIT_INPUT_OPEN", latched=True)
            return

        if self.state == "MOVING" and self.inputs[target]:
            self.step_high = False
            self.state = "QUALIFYING"
            self.qualify_started = self.time_ms
            self.target_open_since = self.time_ms
            return

        if self.state == "QUALIFYING":
            if self.inputs[target]:
                if self.target_open_since is None:
                    self.target_open_since = self.time_ms
                if self.time_ms - self.target_open_since >= self.ENDPOINT_STABLE_MS:
                    self.final_reason = "TARGET_LIMIT_OPEN"
                    self.endpoint_stop[station] = self.active_command
                    self.endpoint_released_at[station] = None
                    self.state = "DRAINING"
                    self.drain_started = self.time_ms
            else:
                self.target_open_since = None
                if self.time_ms - self.qualify_started >= self.QUALIFY_TIMEOUT_MS:
                    self._abort("LIMIT_INPUT_OPEN", latched=True)

    def set_profile(self, profile):
        if self.state != "IDLE":
            return "BUSY"
        periods = {
            "conservative": self.CONSERVATIVE_HALF_PERIOD_US,
            "medium": self.MEDIUM_HALF_PERIOD_US,
            "fast": self.FAST_HALF_PERIOD_US,
        }
        if profile not in periods:
            return "BAD_PROFILE"
        self.profile = profile
        self.selected_half_period_us = periods[profile]
        return "SPEED_ACK"

    def heartbeat(self):
        self.last_host_activity_ms = self.time_ms

    def _current_half_period_ms(self):
        target_ms = self.selected_half_period_us / 1000.0
        if self.pulses < self.RAMP_PULSES:
            remaining = self.RAMP_PULSES - self.pulses
            return target_ms + ((self.CONSERVATIVE_HALF_PERIOD_US / 1000.0) - target_ms) * remaining / self.RAMP_PULSES
        remaining = self.MAX_TRAVEL_STEPS - self.pulses
        if remaining < self.RAMP_PULSES:
            return target_ms + ((self.CONSERVATIVE_HALF_PERIOD_US / 1000.0) - target_ms) * remaining / self.RAMP_PULSES
        return target_ms

    def tick(self, milliseconds=1):
        for _ in range(milliseconds):
            self.time_ms += 1
            self._service_safety()
            if (self.state == "MOVING" and self.motion_started_ms is not None
                    and self.time_ms - self.motion_started_ms >= self.MAX_MOTION_MS):
                self.limit_abort_latched = True
                self.step_high = False
                self.state = "DRAINING"
                self.final_reason = "MOTION_TIMEOUT"
                self.drain_started = self.time_ms
            if self.state == "MOVING" and self.pulses >= self.MAX_TRAVEL_STEPS:
                self.limit_abort_latched = True
                self.step_high = False
                self.state = "DRAINING"
                self.final_reason = "TRAVEL_LIMIT_REACHED"
                self.drain_started = self.time_ms
            if (self.state == "MOVING" and self.step_service_enabled
                    and self.time_ms >= self.next_edge_ms):
                half_period_ms = max(1, int(self._current_half_period_ms()))
                self.step_high = not self.step_high
                self.step_edges += 1
                self.next_edge_ms = self.time_ms + half_period_ms
                if not self.step_high:
                    self.pulses += 1
            if self.state == "DRAINING" and self.time_ms - self.drain_started >= self.DRAIN_MS:
                self.state = "IDLE"
                self.responses.append(self.final_reason)
                if self.final_reason == "TARGET_LIMIT_OPEN":
                    self.position_status = "unknown"
                self.active_command = None

    def set_input(self, name, opened):
        self.inputs[name] = opened
        self._service_safety()

    def restart(self):
        previous_session = self.session
        self.__init__()
        self.session = "fedcba9876543210"
        assert self.session != previous_session


class FirmwarePinAndProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SKETCH.read_text(encoding="utf-8")

    def test_confirmed_limit_gpio_assignments(self):
        for definition in (
            "#define S1_OPEN_LIMIT   15",
            "#define S1_CLOSE_LIMIT  47",
            "#define S2_OPEN_LIMIT   17",
            "#define S2_CLOSE_LIMIT  21",
            "#define STOP_BUTTON     12",
        ):
            self.assertIn(definition, self.source)

    def test_source_backed_step_direction_assignments_preserved(self):
        for definition in ("#define STEP1 4", "#define DIR1  5", "#define STEP2 6", "#define DIR2  7"):
            self.assertIn(definition, self.source)

    def test_no_unverified_enable_pin_is_declared(self):
        self.assertNotRegex(self.source, r"(?m)^\s*#define\s+ENABLE")

    def test_v2_endpoint_capability_and_status_latch_are_present(self):
        self.assertIn("BENCH_NC_ENDPOINT", self.source)
        self.assertIn('motionFinalReason = "TARGET_LIMIT_OPEN"', self.source)
        self.assertIn("limitAbortLatched ? '1' : '0'", self.source)

    def test_existing_open_only_capability_is_not_advertised(self):
        self.assertNotIn("BENCH_OPEN_ONLY", self.source)


class FourLimitPolicySimulationTests(unittest.TestCase):
    def setUp(self):
        self.firmware = BenchPolicyModel()

    def start(self, command, transaction=None):
        if transaction is None:
            transaction = self.firmware.last_transaction + 1
        self.assertEqual(self.firmware.command(self.firmware.session, transaction, command), "ACCEPTED")
        self.firmware.tick(4)
        self.assertGreater(self.firmware.step_edges, 0)

    def reach_endpoint(self, command, limit):
        self.start(command)
        edges_at_stop = self.firmware.step_edges
        self.firmware.set_input(limit, True)
        self.assertFalse(self.firmware.step_high)
        self.assertEqual(self.firmware.step_edges, edges_at_stop)
        self.firmware.tick(20)
        self.firmware.tick(self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")
        self.assertFalse(self.firmware.limit_abort_latched)
        self.assertEqual(self.firmware.position_status, "unknown")

    def test_station_1_open_mapping(self):
        self.assertEqual(COMMANDS["1"][:2], ("Station 1", "OPEN"))

    def test_station_1_close_mapping(self):
        self.assertEqual(COMMANDS["2"][:2], ("Station 1", "CLOSE"))

    def test_station_2_open_mapping(self):
        self.assertEqual(COMMANDS["3"][:2], ("Station 2", "OPEN"))

    def test_station_2_close_mapping(self):
        self.assertEqual(COMMANDS["4"][:2], ("Station 2", "CLOSE"))

    def test_station_1_open_target_stops_without_global_abort(self):
        self.reach_endpoint("1", "S1_OPEN")

    def test_station_1_close_target_stops_without_global_abort(self):
        self.reach_endpoint("2", "S1_CLOSE")

    def test_station_2_open_target_stops_without_global_abort(self):
        self.reach_endpoint("3", "S2_OPEN")

    def test_station_2_close_target_stops_without_global_abort(self):
        self.reach_endpoint("4", "S2_CLOSE")

    def test_target_active_at_start_sends_no_motion(self):
        self.firmware.inputs["S1_OPEN"] = True
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "TARGET_LIMIT_ACTIVE")
        self.assertEqual(self.firmware.step_edges, 0)

    def test_target_held_rejects_reversal_until_released(self):
        self.reach_endpoint("1", "S1_OPEN")
        edges_at_idle = self.firmware.step_edges
        self.assertEqual(self.firmware.command(self.firmware.session, 2, "2"), "ENDPOINT_REVERSE_REQUIRED")
        self.assertEqual(self.firmware.step_edges, edges_at_idle)

    def test_switch_release_never_restarts_motion_automatically(self):
        self.reach_endpoint("1", "S1_OPEN")
        before = self.firmware.step_edges
        self.firmware.set_input("S1_OPEN", False)
        self.firmware.tick(100)
        self.assertEqual(self.firmware.step_edges, before)

    def test_deliberate_reverse_after_stable_release_is_allowed(self):
        self.reach_endpoint("1", "S1_OPEN")
        self.firmware.set_input("S1_OPEN", False)
        self.firmware.tick(self.firmware.RELEASE_STABLE_MS)
        self.assertEqual(self.firmware.command(self.firmware.session, 2, "2"), "ACCEPTED")

    def test_station_1_repeated_open_close_cycles(self):
        self.reach_endpoint("1", "S1_OPEN")
        self.firmware.set_input("S1_OPEN", False)
        self.firmware.tick(self.firmware.RELEASE_STABLE_MS)
        self.start("2")
        self.firmware.set_input("S1_CLOSE", True)
        self.firmware.tick(self.firmware.ENDPOINT_STABLE_MS + self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")
        self.firmware.set_input("S1_CLOSE", False)
        self.firmware.tick(self.firmware.RELEASE_STABLE_MS)
        self.start("1")
        self.firmware.set_input("S1_OPEN", True)
        self.firmware.tick(self.firmware.ENDPOINT_STABLE_MS + self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")

    def test_station_2_repeated_open_close_cycles(self):
        self.reach_endpoint("3", "S2_OPEN")
        self.firmware.set_input("S2_OPEN", False)
        self.firmware.tick(self.firmware.RELEASE_STABLE_MS)
        self.start("4")
        self.firmware.set_input("S2_CLOSE", True)
        self.firmware.tick(self.firmware.ENDPOINT_STABLE_MS + self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")
        self.firmware.set_input("S2_CLOSE", False)
        self.firmware.tick(self.firmware.RELEASE_STABLE_MS)
        self.start("3")
        self.firmware.set_input("S2_OPEN", True)
        self.firmware.tick(self.firmware.ENDPOINT_STABLE_MS + self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")

    def test_same_direction_after_endpoint_is_rejected(self):
        self.reach_endpoint("1", "S1_OPEN")
        self.firmware.set_input("S1_OPEN", False)
        self.firmware.tick(self.firmware.RELEASE_STABLE_MS)
        self.assertEqual(self.firmware.command(self.firmware.session, 2, "1"), "ENDPOINT_REVERSE_REQUIRED")

    def test_other_station_limit_open_at_start_is_not_misclassified(self):
        self.firmware.inputs["S2_OPEN"] = True
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")

    def test_unexpected_opposite_limit_during_motion_latches(self):
        self.start("1")
        self.firmware.set_input("S1_CLOSE", True)
        self.assertTrue(self.firmware.limit_abort_latched)
        self.assertEqual(self.firmware.final_reason, "LIMIT_INPUT_OPEN")

    def test_new_other_station_limit_during_motion_latches(self):
        self.start("1")
        self.firmware.set_input("S2_CLOSE", True)
        self.assertTrue(self.firmware.limit_abort_latched)

    def test_contradictory_same_station_inputs_latch(self):
        self.start("1")
        self.firmware.set_input("S1_OPEN", True)
        self.firmware.set_input("S1_CLOSE", True)
        self.assertTrue(self.firmware.limit_abort_latched)

    def test_target_bounce_does_not_resume_pulses_and_can_qualify(self):
        self.start("1")
        self.firmware.set_input("S1_OPEN", True)
        edges_at_stop = self.firmware.step_edges
        self.firmware.tick(5)
        self.firmware.set_input("S1_OPEN", False)
        self.firmware.tick(5)
        self.firmware.set_input("S1_OPEN", True)
        self.firmware.tick(20 + self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.step_edges, edges_at_stop)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")
        self.assertFalse(self.firmware.limit_abort_latched)

    def test_unqualified_target_glitch_fails_closed(self):
        self.start("1")
        self.firmware.set_input("S1_OPEN", True)
        self.firmware.tick(5)
        self.firmware.set_input("S1_OPEN", False)
        self.firmware.tick(self.firmware.QUALIFY_TIMEOUT_MS)
        self.assertTrue(self.firmware.limit_abort_latched)
        self.assertEqual(self.firmware.final_reason, "LIMIT_INPUT_OPEN")

    def test_emergency_stop_latches_and_blocks_commands(self):
        self.start("1")
        self.firmware.stop_open = True
        self.firmware.tick(1)
        self.assertTrue(self.firmware.stop_latched)
        self.assertFalse(self.firmware.step_high)
        self.firmware.tick(self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.command(self.firmware.session, 2, "2"), "STOP_LATCHED")

    def test_movement_continues_beyond_old_200_step_limit(self):
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")
        self.firmware.tick(1000)
        self.assertGreater(self.firmware.pulses, 200)
        self.assertNotIn("DONE", self.firmware.responses)

    def test_three_speed_profiles_are_deliberately_selectable(self):
        for profile, period in (
            ("conservative", 1000),
            ("medium", 750),
            ("fast", 500),
        ):
            with self.subTest(profile=profile):
                model = BenchPolicyModel()
                self.assertEqual(model.set_profile(profile), "SPEED_ACK")
                self.assertEqual(model.selected_half_period_us, period)

    def test_max_travel_bound_stops_without_done(self):
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")
        self.firmware.watchdog_enabled = False
        self.firmware.pulses = self.firmware.MAX_TRAVEL_STEPS
        self.firmware.tick(1)
        self.firmware.tick(self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TRAVEL_LIMIT_REACHED")
        self.assertTrue(self.firmware.limit_abort_latched)
        self.assertNotIn("DONE", self.firmware.responses)

    def test_communication_watchdog_stops_movement(self):
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")
        self.firmware.watchdog_enabled = True
        self.firmware.tick(self.firmware.COMMUNICATION_WATCHDOG_MS + 1)
        self.assertTrue(self.firmware.limit_abort_latched)
        self.assertEqual(self.firmware.final_reason, "COMMUNICATION_LOST")

    def test_motion_timeout_stops_and_latches_without_completion(self):
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")
        self.firmware.step_service_enabled = False
        self.firmware.watchdog_enabled = False
        self.firmware.tick(self.firmware.MAX_MOTION_MS + self.firmware.DRAIN_MS)
        self.assertTrue(self.firmware.limit_abort_latched)
        self.assertEqual(self.firmware.responses[-1], "MOTION_TIMEOUT")
        self.assertNotIn("DONE", self.firmware.responses)

    def test_lost_response_does_not_replay_duplicate_transaction(self):
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")
        self.firmware.tick(1000)
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "DUPLICATE_TRANSACTION")
        self.assertGreater(self.firmware.pulses, 200)

    def test_restart_changes_session_and_starts_without_motion(self):
        self.start("1")
        self.firmware.restart()
        self.assertEqual(self.firmware.state, "IDLE")
        self.assertEqual(self.firmware.step_edges, 0)
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "1"), "ACCEPTED")

    def test_invalid_command_is_rejected(self):
        self.assertEqual(self.firmware.command(self.firmware.session, 1, "5"), "BAD_COMMAND")
        self.assertEqual(self.firmware.step_edges, 0)

    def test_stale_session_is_rejected(self):
        self.assertEqual(self.firmware.command("0000000000000000", 1, "1"), "STALE_SESSION")
        self.assertEqual(self.firmware.step_edges, 0)

    def test_target_stop_is_aborted_not_done_or_workflow_success(self):
        self.start("1")
        self.firmware.set_input("S1_OPEN", True)
        self.firmware.tick(20 + self.firmware.DRAIN_MS)
        self.assertEqual(self.firmware.responses[-1], "TARGET_LIMIT_OPEN")
        self.assertNotIn("DONE", self.firmware.responses[-1:])
        self.assertEqual(self.firmware.position_status, "unknown")


if __name__ == "__main__":
    unittest.main(verbosity=2)
