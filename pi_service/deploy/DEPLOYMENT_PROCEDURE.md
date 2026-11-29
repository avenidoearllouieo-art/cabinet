# TapTrack NFC/Motor Reliability Release

This version-controlled procedure deploys only the NFC/motor reliability release. It does not modify the Cabinet UI, Cabinet service, Nginx, Labwc autostart, HTTPS origin/certificate, kiosk configuration, or any of the three commissioned environment files. It does not enable actuation, deploy firmware, or roll back to an older controller.

## Verified target

- Branch: `fix/permanent-hardware-reliability`; motor reliability commit: `6a052ef`.
- Systemd: 257. NFC/Cabinet run as `taptrack` and are already enabled.
- Active source root: `/home/taptrack/tap-track-clean/pi_service/nfc_service.py`.
- Active interpreter: `/home/taptrack/tap-track/pi_service/.venv/bin/python`.
- Existing environment files, preserve unchanged and in their existing order:
  `/home/taptrack/tap-track/pi_service/nfc-service.env`,
  `/etc/systemd/system/taptrack-nfc.service.d/bench-actuation-inhibit.env`,
  `/etc/taptrack/workflow-ingress.env`.
- Seven existing NFC drop-ins must remain present and intact. The release adds one later-sorting drop-in without deleting or editing them.
- Runtime socket directory: `/run/taptrack` from `RuntimeDirectory=taptrack`.
- Current `StateDirectory` is unset. This release adds `StateDirectory=taptrack` and `StateDirectoryMode=0700`; the persistent journal is `/var/lib/taptrack/motor-state.json`.
- Verified live SQLite path: `/home/taptrack/tap-track/pi_service/nfc_events.sqlite3`. This is intentionally outside the code release.
- Verified motor device: `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_7C:4F:AD:B5:D8:48-if00`.
- Runtime motor configuration is `four_limits`; actuation currently reads `true`, but the controller is disarmed. The release must force the effective runtime value to `false` before switching code and keep it false afterward.
- Existing Cabinet URL/certificate: `https://192.168.1.45:5177/`, certificate IP SAN `192.168.1.45`. Nginx listens on `0.0.0.0:5177`; LAN requests require Basic Auth, while a verified loopback HTTPS request returns 200 without Basic Auth. Preserve all of this. The kiosk is launched by `/home/taptrack/.config/labwc/autostart`; there is no kiosk systemd unit.

Never copy `nfc.env.example` over a live file. Preserve the existing nine allowed origins exactly. The example records the confirmed SQLite path, adapter, and four-limit mode for reference only.

## 1. Package on Windows

Run in PowerShell after the release contents have been reviewed and committed. The release commit must contain `6a052ef` and this procedure/drop-in templates. Unrelated Cabinet UI changes are excluded from the Pi-only archive. Do not commit or deploy as part of this task.

```powershell
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path '.').Path
$ReleaseRef = '<reviewed-release-commit-or-tag>'
$Release = (git -C $Repo rev-parse "$ReleaseRef^{commit}").Trim()
if ($LASTEXITCODE -ne 0) { throw 'Release ref is not a commit.' }
git -C $Repo merge-base --is-ancestor 6a052ef $Release
if ($LASTEXITCODE -ne 0) { throw 'Release does not contain hardware reliability commit 6a052ef.' }
$DirtyPi = git -C $Repo status --porcelain --untracked-files=all -- pi_service
if ($LASTEXITCODE -ne 0) { throw 'Could not inspect Pi service status.' }
if ($DirtyPi) { throw 'Pi service changes are not committed; do not package a partial release.' }
git -C $Repo show --stat --oneline $Release
if ($LASTEXITCODE -ne 0) { throw 'Could not inspect release commit.' }
$OutputDirectory = Join-Path $Repo 'release-output'
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$Archive = Join-Path $OutputDirectory "taptrack-nfc-$Release.tar.gz"
git -C $Repo archive --format=tar.gz --output=$Archive $Release pi_service
if ($LASTEXITCODE -ne 0) { throw 'git archive failed.' }
$Hash = (Get-FileHash -Algorithm SHA256 $Archive).Hash.ToLowerInvariant()
"$Hash  $(Split-Path -Leaf $Archive)" | Set-Content -Encoding ascii "$Archive.sha256"
Get-FileHash -Algorithm SHA256 $Archive
scp $Archive "taptrack@<pi-host>:/home/taptrack/"
scp "$Archive.sha256" "taptrack@<pi-host>:/home/taptrack/"
```

Record the SHA-256 through a separate trusted channel. The checksum is an integrity check, not a signature. The archive must contain only versioned Pi source. It must not include environment files, SQLite data, journal files, runtime sockets, or Nginx/TLS/auth configuration.

## 2. Pi preflight and protected backups

Run the following in Bash on the Pi. Do not print or paste the contents of environment files or effective Nginx/systemd configuration. If the verified paths or seven drop-ins differ, stop and reconcile before proceeding.

```bash
set -euo pipefail
RELEASE='<full-reviewed-release-commit-sha>'
EXPECTED_SHA256='<sha256-recorded-on-workstation>'
ARCHIVE="/home/taptrack/taptrack-nfc-$RELEASE.tar.gz"
ACTIVE_PYTHON=/home/taptrack/tap-track/pi_service/.venv/bin/python
DB_PATH=/home/taptrack/tap-track/pi_service/nfc_events.sqlite3
DROPIN_DIR=/etc/systemd/system/taptrack-nfc.service.d
BACKUP_DIR="/var/backups/taptrack-nfc/$RELEASE"
printf '%s  %s\n' "$EXPECTED_SHA256" "$ARCHIVE" | sha256sum --check -
systemctl --version | head -n 1
systemctl show taptrack-nfc.service -p LoadState -p FragmentPath -p DropInPaths -p User -p WorkingDirectory -p ExecStart -p EnvironmentFiles -p RuntimeDirectory -p StateDirectory
systemctl show taptrack-cabinet.service -p LoadState -p FragmentPath -p DropInPaths -p User -p WorkingDirectory -p ExecStart
systemctl is-enabled taptrack-nfc.service taptrack-cabinet.service
systemctl is-active taptrack-nfc.service taptrack-cabinet.service
ls -l /dev/serial/by-id/
test -e '/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_7C:4F:AD:B5:D8:48-if00'
test -x "$ACTIVE_PYTHON"
test -f "$DB_PATH"
```

Read `DropInPaths` and confirm all seven existing files remain: `30-taptrack-wait-sync.conf`, `override.conf`, `zz-clean-checkout.conf`, `zz-runtime-directory.conf`, `zzz-motor-commissioning.conf`, `zzzzzz-bench-actuation-inhibit.conf`, and `zzzzzzz-workflow-ingress.conf`. Do not remove, rename, or edit any of them. The added release drop-in name below sorts after these seven; if a later-sorting drop-in exists, stop and resolve precedence before activation.

Verify the running process values without displaying any other environment entries or secrets. This confirms the actual SQLite path and all configured origins instead of assuming template defaults:

```bash
PID=$(systemctl show taptrack-nfc.service -p MainPID --value)
sudo python3 - "$PID" <<'PY'
import sys
pid = sys.argv[1]
with open(f'/proc/{pid}/environ', 'rb') as stream:
    entries = dict(item.split(b'=', 1) for item in stream.read().split(b'\0') if b'=' in item)
expected = {
    'TAPTRACK_NFC_DB_PATH': '/home/taptrack/tap-track/pi_service/nfc_events.sqlite3',
    'TAPTRACK_MOTOR_SERIAL_DEVICE': '/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_7C:4F:AD:B5:D8:48-if00',
    'TAPTRACK_MOTOR_BENCH_MODE': 'four_limits',
}
for key, value in expected.items():
    actual = entries.get(key.encode())
    if actual != value.encode():
        raise SystemExit(f'Unexpected runtime setting: {key}')
origins = entries.get(b'TAPTRACK_NFC_ALLOWED_ORIGINS', b'').decode().split(',')
expected_origins = {
    'http://127.0.0.1:4000', 'http://127.0.0.1:5173', 'http://127.0.0.1:5176',
    'http://127.0.0.1:5177', 'http://localhost:4000', 'http://localhost:5173',
    'http://localhost:5176', 'http://localhost:5177', 'https://192.168.1.45:5177',
}
if set(origins) != expected_origins:
    raise SystemExit('Configured origin set differs from commissioned values')
if b'TAPTRACK_MOTOR_STATE_PATH' in entries:
    raise SystemExit('TAPTRACK_MOTOR_STATE_PATH must remain unset')
print('Verified: database path, four-limit device/profile, all nine origins, default journal path.')
print('Current actuation flag:', entries.get(b'TAPTRACK_MOTOR_ACTUATION_ENABLED', b'<unset>').decode())
PY
```

Capture the active service/cabinet unit and all seven NFC drop-ins under a root-only destination. Capture Nginx using the exact effective prefix/config from `taptrack-cabinet.service`, not the system default. Preserve all three environment files and Labwc autostart. These backups may contain secrets.

```bash
set -euo pipefail
RELEASE='<full-reviewed-release-commit-sha>'
BACKUP_DIR="/var/backups/taptrack-nfc/$RELEASE"
sudo test ! -e "$BACKUP_DIR" || { echo 'Backup destination already exists; choose a new release ID.' >&2; exit 1; }
sudo install -d -o root -g root -m 0700 "$BACKUP_DIR"
sudo install -d -o root -g root -m 0700 "$BACKUP_DIR/systemd" "$BACKUP_DIR/environment"
sudo systemctl cat taptrack-nfc.service 2>&1 | sudo tee "$BACKUP_DIR/taptrack-nfc.effective.txt" >/dev/null
sudo systemctl cat taptrack-cabinet.service 2>&1 | sudo tee "$BACKUP_DIR/taptrack-cabinet.effective.txt" >/dev/null
sudo systemctl show taptrack-nfc.service -p DropInPaths --value | sudo tee "$BACKUP_DIR/nfc-dropin-paths.txt" >/dev/null
mapfile -t DROPINS < <(sudo systemctl show taptrack-nfc.service -p DropInPaths --value | tr ' ' '\n')
[[ "${#DROPINS[@]}" -eq 7 ]] || { echo 'Expected seven NFC drop-ins; stop for review.' >&2; exit 1; }
for file in /etc/systemd/system/taptrack-nfc.service "${DROPINS[@]}"; do
  sudo cp -a --parents -- "$file" "$BACKUP_DIR/systemd/"
done
for file in \
  /home/taptrack/tap-track/pi_service/nfc-service.env \
  /etc/systemd/system/taptrack-nfc.service.d/bench-actuation-inhibit.env \
  /etc/taptrack/workflow-ingress.env; do
  sudo test -f "$file"
  sudo cp -a --parents -- "$file" "$BACKUP_DIR/environment/"
done
sudo test -f /home/taptrack/.config/labwc/autostart
sudo cp -a --parents -- /home/taptrack/.config/labwc/autostart "$BACKUP_DIR/"
sudo /usr/sbin/nginx -T \
  -p /home/taptrack/tap-track-clean/cabinet/ \
  -c /home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf \
  2>&1 | sudo tee "$BACKUP_DIR/nginx-effective.txt" >/dev/null
sudo chmod -R go-rwx "$BACKUP_DIR"
```

Do not change the existing Nginx config, 192.168.1.45 HTTPS origin, IP-SAN certificate, LAN Basic Auth, loopback HTTP-200 behavior, Cabinet build, or Labwc autostart. Do not create a kiosk unit, change authentication, or require DNS/HTTP 401 for this NFC-only release.

## 3. Stage and run the explicit mocked tests

Extract the checked archive to a new versioned directory outside active source. Use the existing interpreter and do not install dependencies into the commissioned venv. The release runner injects a failing `serial.Serial` stub and loads a fixed test list; never use discovery or run `test_esp32_handshake.py` (it opens physical COM7).

```bash
set -euo pipefail
RELEASE='<same-full-reviewed-release-commit-sha>'
RELEASE_ROOT=/home/taptrack/taptrack-releases
RELEASE_DIR="$RELEASE_ROOT/$RELEASE"
ACTIVE_PYTHON=/home/taptrack/tap-track/pi_service/.venv/bin/python
test ! -e "$RELEASE_DIR"
sudo install -d -o taptrack -g taptrack -m 0750 "$RELEASE_ROOT" "$RELEASE_DIR"
sudo -u taptrack tar -xzf "/home/taptrack/taptrack-nfc-$RELEASE.tar.gz" -C "$RELEASE_DIR"
sudo -u taptrack "$ACTIVE_PYTHON" -m pip check
sudo -u taptrack env PYTHONPATH="$RELEASE_DIR/pi_service" \
  "$ACTIVE_PYTHON" -B "$RELEASE_DIR/pi_service/run_identity_tests.py"
```

## 4. Force actuation off and verify before activation

Motor-driver power must be physically isolated and no NFC workflow/recovery operation may be in progress. The current runtime reports actuation enabled but disarmed; disable it before changing the code pointer. Do not edit the three commissioned env files. The added root-owned env file is loaded last by the new drop-in, so its `false` value overrides the existing `true` value without altering those files.

```bash
set -euo pipefail
RELEASE='<same-full-reviewed-release-commit-sha>'
RELEASE_DIR="/home/taptrack/taptrack-releases/$RELEASE"
INHIBIT_ENV=/etc/taptrack/nfc-release-inhibit.env
DROPIN_DIR=/etc/systemd/system/taptrack-nfc.service.d
DROPIN="$DROPIN_DIR/zzzzzzzz-nfc-release.conf"
sudo test ! -e "$INHIBIT_ENV" || { echo 'Inhibit env already exists; inspect and back it up first.' >&2; exit 1; }
sudo test ! -e "$DROPIN" || { echo 'Release drop-in already exists; inspect and back it up first.' >&2; exit 1; }
sudo test -d /etc/taptrack
sudo install -o root -g root -m 0600 \
  "$RELEASE_DIR/pi_service/deploy/taptrack-nfc-actuation-inhibit.env" "$INHIBIT_ENV"
sudo install -d -o root -g root -m 0755 "$DROPIN_DIR"
sudo install -m 0644 "$RELEASE_DIR/pi_service/deploy/taptrack-nfc-actuation-inhibit.conf" "$DROPIN"
sudo systemctl daemon-reload
sudo systemctl show taptrack-nfc.service -p DropInPaths -p EnvironmentFiles
mapfile -t EFFECTIVE_DROPINS < <(systemctl show taptrack-nfc.service -p DropInPaths --value | tr ' ' '\n')
[[ "${#EFFECTIVE_DROPINS[@]}" -eq 8 ]] || { echo 'Expected seven existing plus one release drop-in.' >&2; exit 1; }
[[ "${EFFECTIVE_DROPINS[7]}" == "$DROPIN" ]] || { echo 'Release drop-in is not last in precedence.' >&2; exit 1; }
EFFECTIVE_ENV_FILES=$(systemctl show taptrack-nfc.service -p EnvironmentFiles --value)
for path in \
  /home/taptrack/tap-track/pi_service/nfc-service.env \
  /etc/systemd/system/taptrack-nfc.service.d/bench-actuation-inhibit.env \
  /etc/taptrack/workflow-ingress.env \
  "$INHIBIT_ENV"; do
  [[ "$EFFECTIVE_ENV_FILES" == *"$path"* ]] || { echo "Missing effective EnvironmentFile: $path" >&2; exit 1; }
done
sudo systemctl restart taptrack-nfc.service
sudo systemctl status taptrack-nfc.service --no-pager
PID=$(systemctl show taptrack-nfc.service -p MainPID --value)
sudo python3 - "$PID" <<'PY'
import sys
with open(f'/proc/{sys.argv[1]}/environ', 'rb') as stream:
    values = [item.split(b'=', 1)[1] for item in stream.read().split(b'\0')
              if item.startswith(b'TAPTRACK_MOTOR_ACTUATION_ENABLED=')]
if values != [b'false']:
    raise SystemExit('Actuation inhibit is not effective in the running process')
print('Verified effective running process actuation flag: false')
PY
curl --fail --silent http://127.0.0.1:5001/nfc/status | python3 -c 'import json,sys; m=json.load(sys.stdin)["motor"]; assert m["actuation_enabled"] is False and m["armed"] is False; print("Verified status: actuation disabled and controller disarmed")'
```

Do not proceed unless both the live process environment and `/nfc/status` verify actuation is false and the controller is disarmed. If verification fails, leave driver power isolated and stop; do not activate the release.

## 5. Backup data, configure journal storage, and activate

Stop only `taptrack-nfc.service` after the inhibit is verified. Preserve the existing database at the actual runtime path and its SQLite sidecars. Do not move it under the release directory. If `/var/lib/taptrack` is initially absent, record that fact and allow the new `StateDirectory` setting to create it; do not fabricate a journal file.

```bash
set -euo pipefail
RELEASE='<same-full-reviewed-release-commit-sha>'
BACKUP_DIR="/var/backups/taptrack-nfc/$RELEASE"
DB_PATH=/home/taptrack/tap-track/pi_service/nfc_events.sqlite3
sudo systemctl stop taptrack-nfc.service
sudo test -f "$DB_PATH"
sudo cp -a -- "$DB_PATH" "$BACKUP_DIR/"
for suffix in -wal -shm; do
  if sudo test -f "$DB_PATH$suffix"; then sudo cp -a -- "$DB_PATH$suffix" "$BACKUP_DIR/"; fi
done
if sudo test -d /var/lib/taptrack; then
  sudo cp -a -- /var/lib/taptrack "$BACKUP_DIR/var-lib-taptrack"
else
  printf '%s\n' 'Persistent journal directory was absent before StateDirectory activation.' \
    | sudo tee "$BACKUP_DIR/journal-directory-initially-absent.txt" >/dev/null
fi
```

Create the persistent directory only if absent, retaining systemd's required ownership/mode. Do not replace an existing journal. Atomically create the release symlink, then replace the inhibit-only drop-in with the final NFC release drop-in. Both templates load the inhibit env last; the final one adds the released `ExecStart` and persistent state directives. The seven existing drop-ins and all environment files remain untouched.

```bash
set -euo pipefail
RELEASE='<same-full-reviewed-release-commit-sha>'
RELEASE_DIR="/home/taptrack/taptrack-releases/$RELEASE"
SOURCE_ROOT=/home/taptrack/tap-track-clean/pi_service
TEMP_LINK="$SOURCE_ROOT/.release-$RELEASE"
test ! -e "$TEMP_LINK" && test ! -L "$TEMP_LINK"
sudo -u taptrack ln -sT "$RELEASE_DIR/pi_service" "$TEMP_LINK"
sudo -u taptrack mv -Tf "$TEMP_LINK" "$SOURCE_ROOT/release-current"
sudo install -m 0644 \
  "$RELEASE_DIR/pi_service/deploy/taptrack-nfc-release.conf" \
  /etc/systemd/system/taptrack-nfc.service.d/zzzzzzzz-nfc-release.conf
sudo systemctl daemon-reload
sudo systemd-analyze verify taptrack-nfc.service
sudo systemctl show taptrack-nfc.service \
  -p User -p WorkingDirectory -p ExecStart -p EnvironmentFiles \
  -p RuntimeDirectory -p StateDirectory -p StateDirectoryMode -p DropInPaths
```

Before starting, confirm effective `ExecStart` uses the existing Python at `/home/taptrack/tap-track/pi_service/.venv/bin/python` and the new `release-current/nfc_service.py`; all three commissioned EnvironmentFiles and seven old drop-ins remain listed; the new release drop-in is last; `StateDirectory=taptrack`; and `StateDirectoryMode=0700`. If not, stop and reconcile exact precedence without deleting or editing unrelated drop-ins.

```bash
sudo systemctl start taptrack-nfc.service
sudo systemctl status taptrack-nfc.service --no-pager
PID=$(systemctl show taptrack-nfc.service -p MainPID --value)
sudo python3 - "$PID" <<'PY'
import sys
with open(f'/proc/{sys.argv[1]}/environ', 'rb') as stream:
    env = dict(item.split(b'=', 1) for item in stream.read().split(b'\0') if b'=' in item)
expected = {
    'TAPTRACK_MOTOR_ACTUATION_ENABLED': 'false',
    'TAPTRACK_MOTOR_BENCH_MODE': 'four_limits',
    'TAPTRACK_MOTOR_SERIAL_DEVICE': '/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_7C:4F:AD:B5:D8:48-if00',
    'TAPTRACK_NFC_DB_PATH': '/home/taptrack/tap-track/pi_service/nfc_events.sqlite3',
}
for key, value in expected.items():
    if env.get(key.encode()) != value.encode():
        raise SystemExit(f'Unexpected effective process setting: {key}')
if b'TAPTRACK_MOTOR_STATE_PATH' in env:
    raise SystemExit('TAPTRACK_MOTOR_STATE_PATH must remain unset')
print('Verified actuation=false, four_limits, commissioned serial device and SQLite path; default journal path is active.')
PY
curl --fail --silent http://127.0.0.1:5001/nfc/status | python3 -c 'import json,sys; m=json.load(sys.stdin)["motor"]; assert m["actuation_enabled"] is False and m["armed"] is False and m["bench_mode"] == "four_limits"; print("Verified safe motor status")'
sudo stat -c '%U:%G %a %n' /var/lib/taptrack
sudo test "$(sudo stat -c '%U:%G:%a' /var/lib/taptrack)" = 'taptrack:taptrack:700'
sudo test -f /var/lib/taptrack/motor-state.json
sudo test "$(sudo stat -c '%U:%G:%a' /var/lib/taptrack/motor-state.json)" = 'taptrack:taptrack:600'
```

The journal is outside the release. A missing/corrupt journal keeps the controller disarmed; never copy a previous journal over it to clear a fault. The StateDirectory manages directory ownership/mode at startup. The atomically created JSON journal should be `taptrack:taptrack` mode `0600`. If the service cannot establish or persist journal state, leave actuation false and stop for review.

Finally, confirm the commissioned environment files and original seven drop-ins
are byte-for-byte unchanged from the protected preflight copies:

```bash
set -euo pipefail
BACKUP_DIR="/var/backups/taptrack-nfc/<same-release-sha>"
for path in \
  /home/taptrack/tap-track/pi_service/nfc-service.env \
  /etc/systemd/system/taptrack-nfc.service.d/bench-actuation-inhibit.env \
  /etc/taptrack/workflow-ingress.env; do
  sudo cmp -s -- "$path" "$BACKUP_DIR/environment$path" || { echo "Commissioned environment changed: $path" >&2; exit 1; }
done
mapfile -t ORIGINAL_DROPINS < <(sudo cat "$BACKUP_DIR/nfc-dropin-paths.txt" | tr ' ' '\n')
[[ "${#ORIGINAL_DROPINS[@]}" -eq 7 ]] || { echo 'Backup does not contain seven original drop-ins.' >&2; exit 1; }
for path in "${ORIGINAL_DROPINS[@]}"; do
  sudo cmp -s -- "$path" "$BACKUP_DIR/systemd$path" || { echo "Existing systemd drop-in changed: $path" >&2; exit 1; }
done
```
Verify the Cabinet remains active and unchanged; do not restart it or Nginx. Preserve the Labwc autostart and verify the current HTTPS endpoint continues to use the IP SAN. The NFC release does not install a kiosk unit or require DNS/HTTP-401 readiness.

## 6. Fail-safe rollback

Do not restore an older controller or any unit that ignores pending transactions/persisted faults. Do not delete the release symlink, journal, inhibit file, or any of the seven existing drop-ins. If activation or verification fails, keep motor-driver power physically isolated, leave the actuation-inhibit env/drop-in in place, stop and mask only the NFC service, and leave the Cabinet/Nginx/Labwc configuration unchanged.

```bash
set -euo pipefail
RELEASE='<same-reviewed-release-sha>'
BACKUP_DIR="/var/backups/taptrack-nfc/$RELEASE"
UNIT=/etc/systemd/system/taptrack-nfc.service
UNIT_BACKUP="$BACKUP_DIR/taptrack-nfc.service.pre-mask"
DROPIN=/etc/systemd/system/taptrack-nfc.service.d/zzzzzzzz-nfc-release.conf
INHIBIT_ENV=/etc/taptrack/nfc-release-inhibit.env
sudo test -f "$DROPIN"
sudo test -f "$INHIBIT_ENV"
sudo test ! -e "$UNIT_BACKUP" || { echo 'Primary-unit backup already exists; stop for review.' >&2; exit 1; }
sudo systemctl stop taptrack-nfc.service || true
if sudo systemctl is-active --quiet taptrack-nfc.service; then
  echo 'NFC service is still active; refusing rollback mask.' >&2
  exit 1
fi
sudo test -f "$UNIT"
sudo mv -- "$UNIT" "$UNIT_BACKUP"
sudo test ! -e "$UNIT" || { echo 'Primary unit still exists after backup move.' >&2; exit 1; }
sudo ln -s /dev/null "$UNIT"
sudo systemctl daemon-reload
[[ "$(sudo systemctl is-enabled taptrack-nfc.service)" == masked ]] || { echo 'NFC service is not masked.' >&2; exit 1; }
if sudo systemctl is-active --quiet taptrack-nfc.service; then
  echo 'NFC service is active despite the rollback mask.' >&2
  exit 1
fi
sudo systemctl show taptrack-nfc.service -p LoadState -p FragmentPath -p DropInPaths
```

A later recovery requires a reviewed transaction-aware release and a separate operator approval. Unmasking or starting the NFC service is not part of rollback. Never enable motor actuation as a rollback or recovery step.

## Dependencies and verification boundary

The workstation needs Git, PowerShell, `Get-FileHash`, and OpenSSH `scp`. The Pi uses the existing Python 3 venv, systemd 257, `tar`, `sha256sum`, Python standard library, curl, and Nginx. The explicit `run_identity_tests.py` runner loads only mocked hardware-independent tests and replaces `serial.Serial` with a failing stub. It does not discover tests. Never run `unittest discover` or `test_esp32_handshake.py`; that diagnostic opens physical COM7.

Tests do not verify physical switches, the unavailable commissioned ESP32 source/image, Nginx/TLS runtime, systemd drop-in precedence on the Pi, or motor movement. No physical deployment, reboot, firmware flash, or actuation is authorized by this procedure.
