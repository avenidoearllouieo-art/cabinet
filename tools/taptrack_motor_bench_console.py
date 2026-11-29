"""Read-only/raw-serial bench utility for detached TapTrack motors."""

from __future__ import annotations

import argparse
import secrets
import threading
import time

import serial


COMMANDS = {
    "1": "Station 1 OPEN",
    "2": "Station 1 CLOSE",
    "3": "Station 2 OPEN",
    "4": "Station 2 CLOSE",
}
PROFILES = ("conservative", "medium", "fast")


def read_frame(port: serial.Serial, timeout: float = 1.0) -> str:
    port.timeout = timeout
    line = port.readline()
    return line.decode("ascii", errors="replace").strip()


def send(port: serial.Serial, frame: str) -> None:
    port.write((frame + "\n").encode("ascii"))
    port.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="TapTrack detached-motor raw serial bench utility")
    parser.add_argument("--device", default=r"COM7")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--profile", choices=PROFILES, default="conservative")
    parser.add_argument("--command", choices=tuple(COMMANDS), action="append", required=True)
    parser.add_argument("--transaction-start", type=int, default=1)
    args = parser.parse_args()

    stop = threading.Event()

    with serial.Serial(args.device, args.baud, timeout=0.25) as port:
        nonce = secrets.token_hex(8)
        send(port, f"HELLO,2,{nonce}")
        ready = read_frame(port)
        print(ready)
        fields = ready.split(",")
        if len(fields) < 5 or fields[0] != "READY":
            raise SystemExit("No usable READY response from ESP32")
        session = fields[2]

        send(port, f"STATUS,2,{secrets.token_hex(8)}")
        print(read_frame(port))

        send(port, f"SPEED,2,{session},{args.profile}")
        print(read_frame(port))

        def heartbeat() -> None:
            while not stop.is_set():
                send(port, f"PING,2,{secrets.token_hex(8)}")
                stop.wait(0.250)

        heartbeat_thread = threading.Thread(target=heartbeat, daemon=True)
        heartbeat_thread.start()

        transaction = args.transaction_start
        try:
            for command in args.command:
                send(port, f"CMD,2,{session},{transaction},{command}")
                print(f"Transaction {transaction}: {COMMANDS[command]}")
                deadline = time.monotonic() + 10.5
                while time.monotonic() < deadline:
                    frame = read_frame(port, 0.250)
                    if not frame:
                        continue
                    print(frame)
                    if ",PONG," in "," + frame:
                        continue
                    fields = frame.split(",")
                    if len(fields) >= 5 and fields[0] == "RSP" and fields[3] == str(transaction):
                        if fields[4] in ("DONE", "ABORTED", "REJECTED"):
                            break
                transaction += 1
        finally:
            stop.set()
            heartbeat_thread.join(timeout=1.0)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
