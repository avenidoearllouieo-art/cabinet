# Four-Limit NC Endpoint Bench Candidate

**Status: local candidate only. Not flashed, deployed, or approved for a loaded shutter.** The 24 V motor supply must remain physically isolated during source editing, compilation, and simulated tests. Physical testing is a separate supervised activity with both motors detached from the shutter.

## Findings and Uncertainty

The bounded search did not recover `taptrack_nc_endpoint_bench.ino` from Git history, repository firmware folders, Downloads, Arduino cache roots, or generated `.ino.cpp` files. The exact firmware currently flashed is therefore unverified.

The available open-only sketch checks the active target NC input and reports any raw opening as `LIMIT_INPUT_OPEN`; it has no four-limit status contract or endpoint-specific response. The downloaded four-limit sketch also treats a target opening as `LIMIT_INPUT_OPEN`, uses proposed GPIOs 8-11 rather than the supplied confirmed 15/47/17/21 map, and lacks the RC3 `STATUS` exchange. These sources show how the observed failure can occur, but do not prove which sketch or pin caused the live event. Switch bounce, wiring, and actual flashed code remain unverified.

The candidate stops the STEP output on the first target input opening, then requires a stable open input for 20 ms within a 300 ms qualification window before reporting `TARGET_LIMIT_OPEN`. An unqualified open, a newly opening non-target input, contradictory same-station limits, or a motion timeout remains a latched safety abort. Releasing a switch never resumes motion. A target stop leaves position `unknown`; it does not prove shutter travel.

One normally closed contact cannot distinguish a pressed endpoint from a broken wire. This behavior is only for unloaded bench commissioning. Loaded operation requires independently engineered position sensing, supervised wiring, safe homing, mechanical restraint/braking, and safety-rated interlocks appropriate to the shutter risk assessment.

## Pin and Board Contract

Compile target: Arduino **ESP32S3 Dev Module**, Espressif Arduino core 3.3.12, `USBMode=hwcdc`, `CDCOnBoot=cdc`; remaining menu options use the core defaults (`CPUFreq=240`, `FlashMode=qio`, `FlashSize=4M`, `PartitionScheme=default`, `PSRAM=disabled`, `LoopCore=1`, `EventsCore=1`). The physical ESP32-S3 module/carrier revision and installed flash/PSRAM size have not been independently confirmed. This is a compile target only; verify the exact module and board wiring before any manual upload.

Limit inputs confirmed for this candidate:

| Signal | GPIO |
| --- | ---: |
| Station 1 OPEN, command 1 | 15 |
| Station 1 CLOSE, command 2 | 47 |
| Station 2 OPEN, command 3 | 17 |
| Station 2 CLOSE, command 4 | 21 |
| Isolated low-voltage emergency-stop contact | 12 |

NC input convention is `INPUT_PULLUP`: LOW means circuit closed; HIGH means pressed or open wire. Never connect mains E-stop contacts to ESP32 GPIO. The E-stop requires its own isolated low-voltage contact and an independent hardware motor-power cutoff.

Existing source sketches `motor/motor.ino`, `firmware/esp32/taptrack_two_open_limits_usb_bench/taptrack_two_open_limits_usb_bench.ino`, and the downloaded bench sketch all use these motor signal assignments:

| Driver signal | Station 1 | Station 2 |
| --- | ---: | ---: |
| STEP/PUL | GPIO 4 | GPIO 6 |
| DIR | GPIO 5 | GPIO 7 |

No ENABLE/ENA GPIO assignment appears in the available firmware sources or local hardware documentation. This candidate deliberately defines no ENABLE pin. Do not infer the TB6600 enable polarity or wiring; verify the installed driver harness and independent cutoff from the actual hardware documentation before any powered bench test.

Direction levels preserve the existing source mapping: HIGH for OPEN, LOW for CLOSE. Verify unloaded direction physically before connecting any mechanism.

## V2 Protocol

The candidate retains the RC3 frame format, nonce-correlated `HELLO`/`READY`, session identity, monotonic transaction IDs, and `ACCEPTED` / `BUSY` / terminal response sequence. Commands remain `1=S1 OPEN`, `2=S1 CLOSE`, `3=S2 OPEN`, `4=S2 CLOSE`. Status reports `BENCH_NC_ENDPOINT` and the RC3 13-field `STATE` frame: session, nonce, last transaction, motion state, E-stop latch, S1/S2 OPEN inputs, S1/S2 CLOSE inputs, limit-abort latch, capability.

A stable target stop is `RSP,2,<session>,<transaction>,ABORTED,<command>,TARGET_LIMIT_OPEN`; the corresponding `STATE` must show IDLE, the same transaction, target input open, E-stop clear, and limit-abort latch clear. The Python controller records position unknown and outcome uncertain. It must not be interpreted as physical completion.

Unexpected limit and timeout aborts use the RC3-compatible `LIMIT_INPUT_OPEN` and `MOTION_TIMEOUT` reasons respectively and remain latched. Firmware accepts no replayed transaction. After a target stop, only a deliberate opposite-direction command for that same station may be accepted, and only after the endpoint input has been released stably for 20 ms. A held switch, same-direction command, invalid command, stale session, or duplicate transaction sends no pulses.

Movement is endpoint-seeking rather than fixed-pulse: it continues until the corresponding limit qualifies, a genuine safety fault occurs, 10 seconds elapse, or 10,000 complete STEP pulses are issued. Neither bound proves physical cabinet position.

Speed profiles are deliberately selected by `SPEED,2,<session>,conservative|medium|fast`. Conservative is 1000 us half-period (500 Hz), medium is 750 us (approximately 667 Hz), and fast is 500 us (1000 Hz). Commands accelerate over 200 pulses and decelerate toward a travel-bound stop over the final 200 pulses; a limit, E-stop, timeout, or watchdog stops STEP immediately without waiting for deceleration.

The firmware requires a host activity frame every 750 ms while movement or endpoint qualification is active. The Python controller sends `PING,2,<nonce>` and ignores `PONG,2,<session>,<nonce>`. Raw serial commissioning can use `tools/taptrack_motor_bench_console.py`, which sends the required heartbeat automatically. Serial loss, timeout, or travel-bound arrival is latched as uncertain and never replays a command.

## Compile and Simulate

Compile only; this does not upload firmware:

```powershell
$Cli = Join-Path $env:LOCALAPPDATA 'Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'
$Build = Join-Path $env:TEMP 'taptrack-esp32s3-four-limit-build'
& $Cli compile --fqbn 'esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc' `
  --build-path $Build firmware\esp32\taptrack_four_limit_nc_endpoint_bench
if ($LASTEXITCODE -ne 0) { throw 'Firmware compile failed.' }
```

Run the policy simulator, which uses no serial port, Cabinet, NFC, backend, database, or member session:

```powershell
python -B firmware\esp32\taptrack_four_limit_nc_endpoint_bench\test_bench_policy.py
```

It covers the four command mappings and target stops, repeated cycles for both stations, target-held rejection, bounce qualification, unexpected and contradictory inputs, emergency stop, timeout, travel bounds, communication loss, speed profiles, pulse timing, session/transaction rejection, lost response/no replay, restart/no automatic motion, and unknown physical position. This is a deterministic policy model, not execution of the compiled ESP32 binary. Neither compile nor simulation is a physical hardware test.

## Controlled Unloaded Bench Procedure

This procedure is not a Cabinet UI test and must not create, complete, or modify any member access session.

1. Keep the 24 V motor supply physically isolated while inspecting wiring and flashing. Confirm both motors are detached from the shutter, mechanically restrained, and cannot pull on people or wiring. Have a qualified operator at the independent cutoff and accessible E-stop.
2. Verify STEP/DIR wiring against the actual installed TB6600 harness. Confirm all four NC inputs on the GPIOs above with a meter while power is isolated. Do not proceed if ENA wiring, board revision, ground reference, switch contact, or E-stop isolation is uncertain.
3. After the compile artifact is reviewed, flash only by an explicit human action with the selected board profile and a verified serial port. Do not use the older OPEN-only or proposed-GPIO sketch. Keep motor power isolated during flash.
4. Open a raw serial console at 115200 baud with LF line endings. Send `HELLO,2,0123456789abcdef`; record the returned session from `READY,2,<session>,0123456789abcdef,0,IDLE`. Send `STATUS,2,0123456789abcdef` and verify `BENCH_NC_ENDPOINT`, all four NC inputs closed, and both safety latches clear.
5. For each station, issue only one command at a time using strictly increasing transaction IDs. The heartbeat utility below can run the sequence without manual repeated `STATUS` or `PING` frames. Frames are `CMD,2,<session>,1,1` (S1 OPEN), `CMD,2,<session>,2,2` (S1 CLOSE), `CMD,2,<session>,3,3` (S2 OPEN), and `CMD,2,<session>,4,4` (S2 CLOSE). First verify protocol and E-stop with motor power isolated. For powered unloaded checks, energize only under direct supervision with the physical cutoff available.
6. During each movement, manually activate only its corresponding target switch. STEP must go LOW immediately. Hold the switch through the stable-input qualification and terminal reply. Expect `ABORTED,...,TARGET_LIMIT_OPEN`, then verify the matching status transaction, IDLE, target input open, and both latches clear. Position remains unknown.
7. Release the target switch. Verify no STEP edges occur automatically. A repeated same-direction request and a reverse request while the switch remains held must be rejected. After the input has been stably closed for at least 20 ms, issue a new explicit opposite-direction transaction and verify only that station moves.
8. Test switch bounce, a newly opening opposite limit, contradictory same-station inputs, E-stop, timeout, serial disconnect, duplicate/stale transaction, and ESP32 reset with the motor power isolated or with supervised unloaded conditions appropriate to the test. Unexpected limits, timeout, E-stop, communication uncertainty, or persistence/recovery problems end the test: physically isolate power and use the explicit RC3 recovery procedure. Never replay a command.
9. Repeat for Station 2.

## Local Raw-Serial Commissioning Utility

Keep 24 V isolated until the unloaded procedure is approved. The utility opens the serial port, changes the four-limit profile explicitly, sends commands one at a time, and maintains the 250 ms PING heartbeat. It does not use NFC, Cabinet, Django, or the production database.

Status-only verification, with no SPEED or CMD frames:

```powershell
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --status-only --device COM4
```

Conservative Station 1 OPEN/CLOSE:

```powershell
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --device COM4 --profile conservative --command 1
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --device COM4 --profile conservative --command 2
```

Conservative Station 2 OPEN/CLOSE:

```powershell
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --device COM4 --profile conservative --command 3
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --device COM4 --profile conservative --command 4
```

Medium and fast supervised profiles:

```powershell
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --device COM4 --profile medium --command 1
.\.venv\Scripts\python.exe -B tools\taptrack_motor_bench_console.py --device COM4 --profile fast --command 1
```

Use `--transaction-start <new-id>` only when an explicit firmware-history-compatible ID is required. Otherwise the console derives `last_transaction + 1` from STATUS. Never reuse or replay a transaction ID. The console sends PING every 250 ms while waiting and stops without another CMD on rejection, timeout, missing terminal response, or safety fault.

Use `--profile medium` or `--profile fast` only after a qualified supervised test and never rely on unloaded RPM for loaded-shutter suitability.

For emergency-stop testing, keep the cutoff and E-stop accessible, isolate the 24 V supply, apply the isolated E-stop, then run `--status-only`. It must report the active stop latch and send no CMD. Restart/recovery requires the approved physical procedure and ESP32 power cycle; do not use a bench console command to clear the latch.

For communication-loss testing, start an unloaded command under direct supervision, then physically disconnect USB or remove host serial ownership for more than 750 ms. The firmware must stop STEP pulses and report `COMMUNICATION_LOST` or movement uncertainty after reconnect. Do not reconnect and replay the transaction; inspect fresh STATUS and require recovery for any genuine latch. Record all terminal frames and status fields without recording member identities. Do not connect the shutter or claim Cabinet opening/closing success from detached motor pulses.

## RC3 Pi Configuration Gate

No Pi configuration was changed for this candidate. The current RC3 code checks `TAPTRACK_MOTOR_FOUR_LIMITS_CONFIRMED=true` when `TAPTRACK_MOTOR_BENCH_MODE=four_limits` and actuation is enabled. If a local file still uses the obsolete `TAPTRACK_MOTOR_BENCH_FOUR_LIMITS_CONFIRMED` name, the future reviewed migration is to the exact `TAPTRACK_MOTOR_FOUR_LIMITS_CONFIRMED=true` key; do not set or deploy it as part of this firmware preparation. Keep `TAPTRACK_MOTOR_ACTUATION_ENABLED=false` until physical safety review, tested firmware, and separately approved commissioning are complete.
