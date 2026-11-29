"""TapTrack detached-motor commissioning serial utility.

This utility does not create NFC, Cabinet, Django, or database events. It is
an explicit local safety-check tool for motors that are detached from the shutter.
"""

from __future__ import annotations

import argparse
import secrets
import time
from dataclasses import dataclass

import serial


COMMANDS = {
    "1": "Station 1 OPEN",
    "2": "Station 1 CLOSE",
    "3": "Station 2 OPEN",
    "4": "Station 2 CLOSE",
}
TARGETS = {
    "1": ("Station 1", "OPEN", 7),
    "2": ("Station 1", "CLOSE", 9),
    "3": ("Station 2", "OPEN", 8),
    "4": ("Station 2", "CLOSE", 10),
}
PROFILES = ("conservative", "medium", "fast")

EXIT_OK = 0
EXIT_SERIAL = 2
EXIT_PREFLIGHT = 3
EXIT_SAFETY = 4
EXIT_PROTOCOL = 5
EXIT_SPEED = 6
EXIT_TRANSACTION = 7
EXIT_MOVEMENT = 8
EXIT_TIMEOUT = 9
EXIT_WRITE = 10


class BenchError(RuntimeError):
    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass(frozen=True)
class Status:
    session: str
    nonce: str
    last_transaction: int
    motion: str
    stop_latched: bool
    s1_open: bool
    s2_open: bool
    s1_close: bool
    s2_close: bool
    limit_abort_latched: bool
    capability: str

    @property
    def healthy_idle(self) -> bool:
        return (
            self.motion == "IDLE"
            and not self.stop_latched
            and not self.limit_abort_latched
            and not any((self.s1_open, self.s2_open, self.s1_close, self.s2_close))
        )


def parse_status(frame: str, nonce: str) -> Status:
    fields = frame.split(",")
    if len(fields) != 13:
        raise BenchError("Malformed STATUS: expected 13 fields.", EXIT_PROTOCOL)
    if fields[:2] != ["STATE", "2"]:
        raise BenchError("Malformed STATUS or unsupported protocol version.", EXIT_PROTOCOL)
    if fields[3] != nonce:
        raise BenchError("STATUS nonce does not match the request.", EXIT_PROTOCOL)
    if fields[5] not in ("IDLE", "MOVING", "DRAINING"):
        raise BenchError("STATUS contains an invalid motion state.", EXIT_PROTOCOL)
    try:
        last_transaction = int(fields[4])
    except ValueError:
        raise BenchError("STATUS contains an invalid transaction ID.", EXIT_PROTOCOL)
    binary_fields = fields[6:12]
    if any(value not in ("0", "1") for value in binary_fields):
        raise BenchError("STATUS contains invalid safety fields.", EXIT_PROTOCOL)
    if fields[12] != "BENCH_NC_ENDPOINT":
        raise BenchError("ESP32 capability is not BENCH_NC_ENDPOINT.", EXIT_PROTOCOL)
    return Status(
        session=fields[2], nonce=nonce, last_transaction=last_transaction,
        motion=fields[5], stop_latched=fields[6] == "1",
        s1_open=fields[7] == "1", s2_open=fields[8] == "1",
        s1_close=fields[9] == "1", s2_close=fields[10] == "1",
        limit_abort_latched=fields[11] == "1", capability=fields[12],
    )


def read_line(port, deadline: float) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BenchError("Serial response deadline expired.", EXIT_TIMEOUT)
    port.timeout = min(0.250, remaining)
    raw = port.readline()
    if not raw:
        raise BenchError("Serial response timeout: no complete line received.", EXIT_TIMEOUT)
    if not raw.endswith(b"\n"):
        raise BenchError("Serial response is incomplete or not LF terminated.", EXIT_PROTOCOL)
    try:
        return raw.decode("ascii").rstrip("\r\n")
    except UnicodeDecodeError:
        raise BenchError("Serial response contains invalid ASCII.", EXIT_PROTOCOL)


def read_until(port, deadline: float, predicate) -> str:
    while time.monotonic() < deadline:
        frame = read_line(port, deadline)
        print(frame)
        if predicate(frame):
            return frame
    raise BenchError("Serial response deadline expired.", EXIT_TIMEOUT)


def write_frame(port, frame: str) -> None:
    try:
        port.write_timeout = 0.500
        encoded = (frame + "\n").encode("ascii")
        written = port.write(encoded)
        if written != len(encoded):
            raise BenchError("Serial write was incomplete.", EXIT_WRITE)
        port.flush()
    except BenchError:
        raise
    except serial.SerialTimeoutException:
        raise BenchError(f"Serial write timeout for {frame.split(',')[0]}.", EXIT_WRITE)
    except serial.SerialException as error:
        raise BenchError(f"Serial write failed: {error}", EXIT_WRITE)


class BenchConsole:
    def __init__(self, port, *, read_timeout: float = 1.0, movement_timeout: float = 10.5,
                 heartbeat_interval: float = 0.250) -> None:
        self.port = port
        self.read_timeout = read_timeout
        self.movement_timeout = movement_timeout
        self.heartbeat_interval = heartbeat_interval

    def hello(self) -> tuple[str, str]:
        nonce = secrets.token_hex(8)
        write_frame(self.port, f"HELLO,2,{nonce}")
        frame = read_until(
            self.port, time.monotonic() + self.read_timeout,
            lambda item: item.startswith("READY,2,"),
        )
        fields = frame.split(",")
        if len(fields) != 6:
            raise BenchError("Malformed READY response.", EXIT_PROTOCOL)
        if fields[:2] != ["READY", "2"]:
            raise BenchError("READY protocol or version mismatch.", EXIT_PROTOCOL)
        if fields[3] != nonce:
            raise BenchError("READY nonce does not match the HELLO nonce.", EXIT_PROTOCOL)
        if len(fields[2]) != 16 or any(ch not in "0123456789abcdef" for ch in fields[2]):
            raise BenchError("READY contains an invalid session ID.", EXIT_PROTOCOL)
        if not fields[4].isdigit():
            raise BenchError("READY contains an invalid transaction history.", EXIT_PROTOCOL)
        if fields[5] != "IDLE":
            raise BenchError("ESP32 is not IDLE after HELLO.", EXIT_PREFLIGHT)
        return fields[2], nonce

    def status(self, session: str) -> Status:
        nonce = secrets.token_hex(8)
        write_frame(self.port, f"STATUS,2,{nonce}")
        frame = read_until(
            self.port, time.monotonic() + self.read_timeout,
            lambda item: item.startswith("STATE,2,"),
        )
        status = parse_status(frame, nonce)
        if status.session != session:
            raise BenchError("STATUS session ID does not match READY.", EXIT_PROTOCOL)
        return status

    def speed(self, session: str, profile: str) -> None:
        write_frame(self.port, f"SPEED,2,{session},{profile}")
        deadline = time.monotonic() + self.read_timeout
        frame = read_until(
            self.port, deadline,
            lambda item: item.startswith("SPEED_ACK,2,") or item.startswith("ERR,2,"),
        )
        fields = frame.split(",")
        if len(fields) >= 3 and fields[:2] == ["ERR", "2"]:
            reason = fields[3] if len(fields) >= 4 else "UNKNOWN"
            raise BenchError(f"ESP32 rejected speed profile: {reason}.", EXIT_SPEED)
        if fields != ["SPEED_ACK", "2", session, profile]:
            raise BenchError("SPEED_ACK session or profile mismatch.", EXIT_SPEED)

    def preflight(self, session: str) -> Status:
        status = self.status(session)
        if status.stop_latched:
            raise BenchError("Emergency-stop latch is active. Clear it with the approved recovery procedure.", EXIT_SAFETY)
        if status.limit_abort_latched:
            raise BenchError("Firmware limit-abort latch is active. Clear it with the approved recovery procedure.", EXIT_SAFETY)
        if status.motion != "IDLE":
            raise BenchError(f"Movement preflight requires IDLE; current state is {status.motion}.", EXIT_PREFLIGHT)
        opened = [
            name for name, active in (
                ("Station 1 OPEN", status.s1_open),
                ("Station 2 OPEN", status.s2_open),
                ("Station 1 CLOSE", status.s1_close),
                ("Station 2 CLOSE", status.s2_close),
            ) if active
        ]
        if opened:
            raise BenchError("Unsafe limit inputs open: " + ", ".join(opened), EXIT_SAFETY)
        return status

    def move(self, session: str, transaction: int, command: str) -> Status:
        write_frame(self.port, f"CMD,2,{session},{transaction},{command}")
        deadline = time.monotonic() + self.movement_timeout
        last_ping = time.monotonic()
        accepted = False
        busy = False

        while time.monotonic() < deadline:
            now = time.monotonic()
            if now - last_ping >= self.heartbeat_interval:
                write_frame(self.port, f"PING,2,{secrets.token_hex(8)}")
                last_ping = now
            try:
                frame = read_line(self.port, deadline)
            except BenchError as error:
                if error.exit_code == EXIT_TIMEOUT:
                    continue
                raise
            print(frame)

            if frame.startswith("PONG,2,"):
                continue
            fields = frame.split(",")
            if len(fields) not in (6, 7):
                raise BenchError("Malformed movement response.", EXIT_PROTOCOL)
            if fields[:2] != ["RSP", "2"]:
                raise BenchError("Unexpected frame while waiting for movement terminal response.", EXIT_PROTOCOL)
            if fields[2] != session:
                raise BenchError("Movement response session mismatch.", EXIT_PROTOCOL)
            if fields[3] != str(transaction):
                raise BenchError("Movement response transaction mismatch.", EXIT_PROTOCOL)
            if fields[5] != command:
                raise BenchError("Movement response command mismatch.", EXIT_PROTOCOL)

            status_name = fields[4]
            if status_name == "ACCEPTED":
                accepted = True
                continue
            if status_name == "BUSY":
                busy = True
                continue
            if status_name == "REJECTED":
                reason = fields[6] if len(fields) == 7 else "UNKNOWN"
                raise BenchError(f"Movement rejected: {reason}", EXIT_MOVEMENT)
            if status_name == "DONE":
                if not accepted or not busy:
                    raise BenchError("DONE arrived without ACCEPTED and BUSY.", EXIT_PROTOCOL)
                raise BenchError("Unexpected DONE: terminal target-limit stop was not qualified.", EXIT_MOVEMENT)
            if status_name == "ABORTED":
                reason = fields[6] if len(fields) == 7 else "UNKNOWN"
                if reason != "TARGET_LIMIT_OPEN":
                    raise BenchError(f"Movement aborted with unsafe reason: {reason}", EXIT_SAFETY if reason in ("STOP_LATCHED", "LIMIT_INPUT_OPEN") else EXIT_MOVEMENT)
                if not accepted or not busy:
                    raise BenchError("TARGET_LIMIT_OPEN arrived without ACCEPTED and BUSY.", EXIT_PROTOCOL)
                return self.verify_endpoint(session, transaction, command)
            raise BenchError(f"Unexpected movement status: {status_name}", EXIT_MOVEMENT)

        raise BenchError("Missing terminal movement response.", EXIT_TIMEOUT)

    def verify_endpoint(self, session: str, transaction: int, command: str) -> Status:
        deadline = time.monotonic() + 1.500
        last_status = None
        while time.monotonic() < deadline:
            last_status = self.status(session)
            if last_status.motion == "IDLE":
                break
            time.sleep(0.050)
        if last_status is None:
            raise BenchError("No post-limit STATUS response.", EXIT_TIMEOUT)
        if last_status.last_transaction != transaction:
            raise BenchError("Post-limit transaction history mismatch.", EXIT_TRANSACTION)
        if last_status.motion != "IDLE":
            raise BenchError("Post-limit motion did not return to IDLE.", EXIT_MOVEMENT)
        if last_status.stop_latched or last_status.limit_abort_latched:
            raise BenchError("Post-limit safety latch is active.", EXIT_SAFETY)
        target_active = {
            "1": last_status.s1_open,
            "2": last_status.s1_close,
            "3": last_status.s2_open,
            "4": last_status.s2_close,
        }[command]
        if not target_active:
            raise BenchError("Post-limit target switch is not active.", EXIT_SAFETY)
        return last_status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TapTrack detached-motor serial commissioning utility")
    parser.add_argument("--device", default="COM4")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--profile", choices=PROFILES, default="conservative")
    parser.add_argument("--command", choices=tuple(COMMANDS), action="append", default=[])
    parser.add_argument("--transaction-start", type=int)
    parser.add_argument("--status-only", action="store_true")
    parser.add_argument("--read-timeout", type=float, default=1.0)
    parser.add_argument("--movement-timeout", type=float, default=10.5)
    return parser


def main(argv=None, serial_factory=serial.Serial, input_func=input) -> int:
    args = build_parser().parse_args(argv)
    if args.status_only and args.command:
        print("ERROR: --status-only cannot be combined with --command.", end="\n")
        return EXIT_PROTOCOL
    if not args.status_only and not args.command:
        print("ERROR: --command is required unless --status-only is used.", end="\n")
        return EXIT_PROTOCOL

    try:
        port = serial_factory(args.device, args.baud, timeout=min(0.250, args.read_timeout), write_timeout=0.500)
        with port:
            console = BenchConsole(port, read_timeout=args.read_timeout,
                                   movement_timeout=args.movement_timeout)
            session, _ = console.hello()
            status = console.preflight(session)
            print("PREFLIGHT OK: HELLO/STATUS correlated; four limit inputs closed; controller is healthy and IDLE.")
            print(f"Session {session}; firmware last transaction {status.last_transaction}.")

            if args.status_only:
                console.status(session)
                return EXIT_OK

            console.speed(session, args.profile)
            print(f"SPEED ACK OK: {args.profile}")

            transaction = args.transaction_start
            if transaction is None:
                transaction = status.last_transaction + 1
            if transaction <= status.last_transaction:
                raise BenchError("Selected transaction ID is not newer than firmware history.", EXIT_TRANSACTION)

            for command in args.command:
                print(
                    f"READY FOR {COMMANDS[command]}: ensure the 24 V supply is controlled, "
                    "both motors are detached, and the operator cutoff is accessible."
                )
                answer = input_func("Press Enter to send this command, or type cancel: ")
                if answer.strip().lower() == "cancel":
                    print("Bench test cancelled; no movement command sent.")
                    return EXIT_MOVEMENT
                console.move(session, transaction, command)
                print(f"STOP VERIFIED: transaction {transaction}; {COMMANDS[command]} reached qualified target.")
                transaction += 1
            return EXIT_OK
    except BenchError as error:
        print(f"ERROR {error.exit_code}: {error}")
        return error.exit_code
    except serial.SerialTimeoutException:
        print("ERROR 10: bounded serial write timeout.")
        return EXIT_WRITE
    except (serial.SerialException, OSError) as error:
        print(f"ERROR 2: serial communication failure: {error}")
        return EXIT_SERIAL


if __name__ == "__main__":
    raise SystemExit(main())
