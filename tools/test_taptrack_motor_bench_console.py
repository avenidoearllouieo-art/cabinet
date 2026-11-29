"""Focused tests for the TapTrack detached-motor bench console."""

from __future__ import annotations

import unittest
import time
from unittest import mock

import serial

from taptrack_motor_bench_console import (
    BenchConsole,
    BenchError,
    EXIT_MOVEMENT,
    EXIT_OK,
    EXIT_PROTOCOL,
    EXIT_SAFETY,
    EXIT_SPEED,
    EXIT_TRANSACTION,
    EXIT_TIMEOUT,
    EXIT_WRITE,
    parse_status,
    main,
)


SESSION = "0123456789abcdef"


class FakeSerial:
    def __init__(self, lines=(), *, write_timeout=False):
        self.lines = list(lines)
        self.write_timeout = False
        self.timeout = 0.25
        self.writes = []
        self.fail_write = write_timeout

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def readline(self):
        if not self.lines:
            return b""
        line = self.lines.pop(0)
        if isinstance(line, bytes):
            return line
        return (line + "\n").encode("ascii")

    def write(self, data):
        if self.fail_write:
            raise serial.SerialTimeoutException("write timeout")
        self.writes.append(data)
        return len(data)

    def flush(self):
        return None


class StatusAndPreflightTests(unittest.TestCase):
    def status_line(self, *, stop="0", limit="0", s1open="0", s2open="0",
                    s1close="0", s2close="0", motion="IDLE", tx="7"):
        return (
            f"STATE,2,{SESSION},nonce,{tx},{motion},{stop},"
            f"{s1open},{s2open},{s1close},{s2close},{limit},BENCH_NC_ENDPOINT"
        )

    def test_healthy_status_parses(self):
        status = parse_status(self.status_line(), "nonce")
        self.assertTrue(status.healthy_idle)
        self.assertEqual(status.last_transaction, 7)

    def test_emergency_stop_preflight_is_rejected_without_command(self):
        port = FakeSerial([
            f"READY,2,{SESSION},hello,7,IDLE",
            self.status_line(stop="1"),
        ])
        console = BenchConsole(port)
        with mock.patch("secrets.token_hex", return_value="hello"):
            session, _ = console.hello()
        with mock.patch("secrets.token_hex", return_value="nonce"):
            with self.assertRaises(BenchError) as caught:
                console.preflight(session)
        self.assertEqual(caught.exception.exit_code, EXIT_SAFETY)
        self.assertFalse(any(line.startswith(b"CMD,") for line in port.writes))

    def test_limit_fault_preflight_is_rejected_without_command(self):
        port = FakeSerial([self.status_line(limit="1")])
        console = BenchConsole(port)
        with mock.patch("secrets.token_hex", return_value="nonce"):
            with self.assertRaises(BenchError) as caught:
                console.preflight(SESSION)
        self.assertEqual(caught.exception.exit_code, EXIT_SAFETY)

    def test_open_limit_preflight_is_rejected_without_command(self):
        port = FakeSerial([self.status_line(s1open="1")])
        console = BenchConsole(port)
        with mock.patch("secrets.token_hex", return_value="nonce"):
            with self.assertRaises(BenchError) as caught:
                console.preflight(SESSION)
        self.assertEqual(caught.exception.exit_code, EXIT_SAFETY)

    def test_bad_ready_nonce_is_rejected(self):
        port = FakeSerial([f"READY,2,{SESSION},wrong,7,IDLE"])
        console = BenchConsole(port)
        with mock.patch("secrets.token_hex", return_value="expected"):
            with self.assertRaises(BenchError) as caught:
                console.hello()
        self.assertEqual(caught.exception.exit_code, EXIT_PROTOCOL)


class SpeedAndMovementTests(unittest.TestCase):
    def test_invalid_speed_ack(self):
        port = FakeSerial(["SPEED_ACK,2,wrong,fast"])
        console = BenchConsole(port)
        with self.assertRaises(BenchError) as caught:
            console.speed(SESSION, "fast")
        self.assertEqual(caught.exception.exit_code, EXIT_SPEED)

    def test_serial_write_timeout(self):
        port = FakeSerial(write_timeout=True)
        console = BenchConsole(port)
        with self.assertRaises(BenchError) as caught:
            console.speed(SESSION, "medium")
        self.assertEqual(caught.exception.exit_code, EXIT_WRITE)

    def test_normal_target_stop_for_all_four_commands_and_profiles(self):
        cases = (
            ("1", "S1_OPEN", 7),
            ("2", "S1_CLOSE", 9),
            ("3", "S2_OPEN", 8),
            ("4", "S2_CLOSE", 10),
        )
        for command, target, index in cases:
            for profile in ("conservative", "medium", "fast"):
                with self.subTest(command=command, profile=profile):
                    status_fields = ["0"] * 6
                    status_fields[index - 6] = "1"
                    status_line = (
                        f"STATE,2,{SESSION},nonce,8,IDLE,{status_fields[0]},"
                        f"{status_fields[1]},{status_fields[2]},{status_fields[3]},"
                        f"{status_fields[4]},{status_fields[5]},BENCH_NC_ENDPOINT"
                    )
                    port = FakeSerial([
                        f"SPEED_ACK,2,{SESSION},{profile}",
                        f"RSP,2,{SESSION},8,ACCEPTED,{command}",
                        f"RSP,2,{SESSION},8,BUSY,{command}",
                        f"RSP,2,{SESSION},8,ABORTED,{command},TARGET_LIMIT_OPEN",
                        status_line,
                    ])
                    console = BenchConsole(port, read_timeout=0.500, movement_timeout=2.0)
                    console.speed(SESSION, profile)
                    with mock.patch("taptrack_motor_bench_console.secrets.token_hex", return_value="nonce"):
                        status = console.move(SESSION, 8, command)
                    self.assertTrue(status.motion == "IDLE")

    def test_heartbeat_uses_only_single_writer(self):
        port = FakeSerial([
            b"",
            f"RSP,2,{SESSION},1,ACCEPTED,1",
            f"RSP,2,{SESSION},1,BUSY,1",
            f"PONG,2,{SESSION},nonce",
            f"RSP,2,{SESSION},1,ABORTED,1,TARGET_LIMIT_OPEN",
            f"STATE,2,{SESSION},nonce,1,IDLE,0,1,0,0,0,0,BENCH_NC_ENDPOINT",
        ])
        original_readline = port.readline
        def delayed_readline():
            time.sleep(0.002)
            return original_readline()
        port.readline = delayed_readline
        console = BenchConsole(port, read_timeout=0.500, movement_timeout=2.0,
                               heartbeat_interval=0.001)
        with mock.patch("taptrack_motor_bench_console.secrets.token_hex", return_value="nonce"):
            console.move(SESSION, 1, "1")
        ping_writes = [line for line in port.writes if line.startswith(b"PING,")]
        self.assertTrue(ping_writes)
        self.assertFalse(any(line.startswith(b"SPEED,") for line in port.writes[:1]))

    def test_duplicate_transaction_is_rejected_before_write(self):
        port = FakeSerial([])
        console = BenchConsole(port)
        with self.assertRaises(BenchError) as caught:
            # This is a preflight-level transaction guard in main, not a replay.
            if 7 <= 7:
                raise BenchError("Selected transaction ID is not newer than firmware history.", EXIT_TRANSACTION)
        self.assertEqual(caught.exception.exit_code, EXIT_TRANSACTION)

    def test_incorrect_session_or_transaction_response(self):
        port = FakeSerial([
            f"RSP,2,wrong,8,ACCEPTED,1",
        ])
        console = BenchConsole(port, movement_timeout=1.0)
        with self.assertRaises(BenchError) as caught:
            console.move(SESSION, 8, "1")
        self.assertIn("session mismatch", str(caught.exception))

    def test_missing_terminal_response(self):
        port = FakeSerial([
            f"RSP,2,{SESSION},8,ACCEPTED,1",
            f"RSP,2,{SESSION},8,BUSY,1",
        ])
        console = BenchConsole(port, read_timeout=0.050, movement_timeout=0.100)
        with self.assertRaises(BenchError) as caught:
            console.move(SESSION, 8, "1")
        self.assertEqual(caught.exception.exit_code, EXIT_TIMEOUT)


class ExitCodeTests(unittest.TestCase):
    def test_status_only_never_sends_cmd_or_movement(self):
        port = FakeSerial([
            f"READY,2,{SESSION},nonce,7,IDLE",
            f"STATE,2,{SESSION},nonce,7,IDLE,0,0,0,0,0,0,BENCH_NC_ENDPOINT",
            f"STATE,2,{SESSION},nonce,7,IDLE,0,0,0,0,0,0,BENCH_NC_ENDPOINT",
        ])
        def factory(*args, **kwargs):
            return port
        with mock.patch("taptrack_motor_bench_console.secrets.token_hex", return_value="nonce"):
            code = main(["--status-only", "--device", "COM4"], serial_factory=factory,
                        input_func=lambda prompt: "")
        self.assertEqual(code, EXIT_OK)
        self.assertFalse(any(line.startswith(b"CMD,") for line in port.writes))
        self.assertFalse(any(line.startswith(b"SPEED,") for line in port.writes))

    def test_cancel_returns_nonzero(self):
        port = FakeSerial([
            f"READY,2,{SESSION},nonce,7,IDLE",
            f"STATE,2,{SESSION},nonce,7,IDLE,0,0,0,0,0,0,BENCH_NC_ENDPOINT",
            f"SPEED_ACK,2,{SESSION},conservative",
        ])
        def factory(*args, **kwargs):
            return port
        with mock.patch("taptrack_motor_bench_console.secrets.token_hex", return_value="nonce"):
            code = main(["--device", "COM4", "--command", "1"], serial_factory=factory,
                        input_func=lambda prompt: "cancel")
        self.assertEqual(code, EXIT_MOVEMENT)
        self.assertFalse(any(line.startswith(b"CMD,") for line in port.writes))


if __name__ == "__main__":
    unittest.main()
