# TapTrack Raspberry Pi NFC/Motor Deployment

Use [DEPLOYMENT_PROCEDURE.md](DEPLOYMENT_PROCEDURE.md) for the version-controlled NFC-only package, preflight, backup, actuation-inhibit, activation, verification, and fail-safe rollback procedure. This procedure preserves the actual Cabinet/Nginx/HTTPS/Labwc configuration and does not install a kiosk unit or redesign.

## Commissioned Runtime

- Branch: `fix/permanent-hardware-reliability`; reliability code commit: `6a052ef`.
- Systemd 257. NFC/Cabinet run as `taptrack` and are active/enabled. Kiosk runs from `/home/taptrack/.config/labwc/autostart`; no kiosk systemd unit exists.
- NFC source root: `/home/taptrack/tap-track-clean/pi_service`. Active Python: `/home/taptrack/tap-track/pi_service/.venv/bin/python`.
- Active environment files, preserve unchanged: `/home/taptrack/tap-track/pi_service/nfc-service.env`, `/etc/systemd/system/taptrack-nfc.service.d/bench-actuation-inhibit.env`, and `/etc/taptrack/workflow-ingress.env`.
- Seven existing NFC systemd drop-ins are listed and backed up in the procedure. The release adds one higher-priority NFC-only drop-in; it does not delete or edit the existing seven.
- The verified database is `/home/taptrack/tap-track/pi_service/nfc_events.sqlite3`. Keep the DB and any WAL/SHM sidecars outside releases.
- The motor journal is `/var/lib/taptrack/motor-state.json`; systemd provisions `/var/lib/taptrack` with `StateDirectory=taptrack` and `StateDirectoryMode=0700`. Do not set `TAPTRACK_MOTOR_STATE_PATH` or move the journal into a release.
- The commissioned motor device is `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_7C:4F:AD:B5:D8:48-if00`; the active profile is `four_limits`.
- The firmware speed profile is persistent through `TAPTRACK_MOTOR_SPEED_PROFILE=conservative|medium|fast`; conservative is the required startup default. Restart the NFC service only after an approved environment migration; never increase speed automatically.
- The current process reports actuation enabled but the controller disarmed. The install procedure forces the effective flag to false and verifies it in `/proc` and `/nfc/status` before release activation.

The exact ESP32 source/image remains unverified. Four-limit behavior tests are mocked; do not infer firmware compatibility or physical position, and do not enable actuation.

## Network and Cabinet Preservation

Preserve the current external origin `https://192.168.1.45:5177/`, the trusted certificate with IP SAN `192.168.1.45`, the Nginx configuration and listener on `0.0.0.0:5177`, LAN Basic Auth, and the verified loopback HTTPS behavior (HTTP 200 without Basic Auth). Preserve the full allowed-origin list exactly as active. Do not require DNS, a new certificate, HTTP 401 on loopback, or a new kiosk systemd service for the NFC/motor release. Do not alter the Cabinet UI, Nginx, Labwc autostart, or HTTPS configuration.

The active Nginx command is:

```bash
/usr/sbin/nginx -p /home/taptrack/tap-track-clean/cabinet/ -c /home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf -g 'daemon off;'
```

Capture its effective configuration with the same `-p` and `-c` arguments. Do not use the system Nginx default configuration for the preflight backup.

## Verification

The release runner is explicitly hardware-independent and prevents serial-port construction:

```powershell
..\.venv\Scripts\python.exe -B run_identity_tests.py
```

On the Pi, use the active interpreter against the staged source:

```bash
sudo -u taptrack env PYTHONPATH="$RELEASE_DIR/pi_service" \
  /home/taptrack/tap-track/pi_service/.venv/bin/python -B \
  "$RELEASE_DIR/pi_service/run_identity_tests.py"
```

Authenticated Cabinet commissioning is available only at the kiosk origin URL `https://192.168.1.45:5177/?commission=1`. It is authenticated by Nginx and the existing kiosk workflow ingress. It sends one direct motor command without creating a member session or motor-action workflow record. Keep actuation false and motor power isolated until emergency-stop recovery is approved.

The verified Nginx include and backend use both `/run/taptrack-motor-commission.enabled` and the root-owned `/etc/taptrack/motor-commission.in-progress` marker. Either marker blocks normal workflow GET/POST; commissioning commands require both. Service restart preserves both markers. Host reboot clears only `/run`, so workflows remain blocked while commissioning commands are denied. Never recreate the temporary marker automatically, rearm motors, or clear safety recovery. Follow the entry, two-step exit, and interrupted-transition procedures in [DEPLOYMENT_PROCEDURE.md](DEPLOYMENT_PROCEDURE.md).

The retrieved route depends on protected `kiosk-access.conf`, `workflow-proxy-header.conf`, and `kiosk.htpasswd` files under `/etc/taptrack/nginx/`. They are not included here; preserve trusted live backups and stop if any is missing. The paired release packages the versioned workflow include but never overwrites protected files or reloads Nginx.

The four-limit confirmation key migrated from `TAPTRACK_MOTOR_BENCH_FOUR_LIMITS_CONFIRMED` to `TAPTRACK_MOTOR_FOUR_LIMITS_CONFIRMED`. The old key is ignored. This documentation does not authorize changing the commissioned environment; keep `TAPTRACK_MOTOR_ACTUATION_ENABLED=false`.

Never use broad `unittest discover` or run `test_esp32_handshake.py`; that diagnostic opens physical COM7. Tests prove mocked software behavior only. The actual deployment procedure requires actuation false, the controller disarmed, preserved pending/fault state, the expected journal path and ownership, and an unchanged Cabinet service before sign-off.
