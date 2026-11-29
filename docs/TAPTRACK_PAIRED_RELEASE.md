# TapTrack Paired Cabinet and NFC Release

**Candidate status: UNAPPROVED FOR ACTIVATION. Linux staging tests are pending. Do not activate until every required Linux test passes and activation is separately approved.**

This procedure packages one repository commit as a matched Cabinet/NFC release candidate; it is not deployment authorization. It does not change Nginx configuration, systemd units, environment files, certificates, authentication, kiosk autostart, the database, firmware, motor settings, or the motor actuation inhibit.

## Verified Deployment Layout

- Cabinet service: `taptrack-cabinet.service`, enabled and active, user `taptrack`.
- NFC service: `taptrack-nfc.service`, enabled and active, user `taptrack`.
- Cabinet Nginx prefix: `/home/taptrack/tap-track-clean/cabinet/`.
- Cabinet Nginx config: `/home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf`.
- Cabinet document root: `/home/taptrack/tap-track-clean/cabinet/dist`.
- Cabinet HTTPS origin: `https://192.168.1.45:5177`.
- Cabinet `dist` is a real directory, not a symlink; no Cabinet release pointer exists.
- NFC entry point: `/home/taptrack/tap-track-clean/pi_service/release-current/nfc_service.py`.
- NFC interpreter: `/home/taptrack/tap-track/pi_service/.venv/bin/python`.
- NFC `release-current` resolves to `/home/taptrack/taptrack-releases/4bec237b162cb2d97304744a86aaa4bc00c770b7/pi_service`.
- Release inhibit and the active NFC environment confirm `TAPTRACK_MOTOR_ACTUATION_ENABLED=false`.
- There are two Nginx master processes. Control only the master owned by `taptrack-cabinet.service`; never kill/reload the unrelated system Nginx.

Reconfirm every path before deployment. Read the actual DB and journal paths from the active NFC configuration/process; do not infer them from examples.

## Release Contents

Use the full reviewed commit SHA as the initial release ID. A second packaging attempt for the same commit must use a distinct approved build suffix while retaining the source SHA in the manifest. Never reuse a release directory. One immutable archive contains:

- `cabinet/dist/`, built with `npm ci` from the exact committed lockfile.
- NFC runtime modules and requirements required by `nfc_service.py`.
- The explicit mocked identity runner and its six test modules. Never include or run the physical `test_esp32_handshake.py` diagnostic.
- `manifest.json`: release ID, source commit, explicit unapproved activation status, Linux test status, package-lock hash, Node/npm/Vite versions, build command, and hashes for every payload file.
- `SHA256SUMS` for every payload file except the checksum file itself. Record the archive SHA-256 separately through a trusted channel.

Exclude credentials, `.env` files, API keys, `node_modules`, virtual environments, databases/sidecars, media, motor journal/state, runtime sockets, firmware, generated release-output from Git, and obsolete backup sources. The manifest is not a signature.

## Clean-Commit Build

Run after all three commits are complete. This creates an unapproved candidate from a detached clean checkout of the exact final commit, not the dirty working tree. Linux staging tests remain pending; do not activate this artifact. Output below is under `%TEMP%` and does not touch the live Cabinet directory.

```powershell
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path '.').Path
$Commit = '<approved-full-commit-sha>'
$Work = Join-Path $env:TEMP "taptrack-clean-$Commit"
$Payload = Join-Path $env:TEMP "taptrack-payload-$Commit"
$ReleaseId = $Commit
$Archive = Join-Path $env:TEMP "taptrack-paired-$ReleaseId.tar.gz"
if (Test-Path $Work) { throw 'Clean checkout already exists; choose a fresh path.' }
if (Test-Path $Payload) { throw 'Payload already exists; choose a fresh release ID.' }
git clone --no-hardlinks --no-checkout $Repo $Work
if ($LASTEXITCODE -ne 0) { throw 'Could not clone repository.' }
git -C $Work checkout --detach $Commit
if ($LASTEXITCODE -ne 0) { throw 'Could not check out reviewed commit.' }
if (git -C $Work status --porcelain --untracked-files=all) { throw 'Checkout is not clean.' }
foreach ($IgnoredEnv in @('.env', '.env.local', '.env.production', '.env.production.local')) {
  if (Test-Path -LiteralPath (Join-Path $Work "cabinet\$IgnoredEnv")) { throw "Ignored build environment file present: $IgnoredEnv" }
}
New-Item -ItemType Directory -Force -Path (Join-Path $Payload 'cabinet') | Out-Null
$InheritedViteEnv = @{}
Get-ChildItem Env: | Where-Object { $_.Name -like 'VITE_*' } | ForEach-Object {
  $InheritedViteEnv[$_.Name] = $_.Value
  Remove-Item "Env:$($_.Name)"
}
$InheritedDeviceApiKey = [Environment]::GetEnvironmentVariable('DEVICE_API_KEY', 'Process')
Remove-Item Env:DEVICE_API_KEY -ErrorAction SilentlyContinue
$env:VITE_NFC_BRIDGE_URL = '/nfc-bridge/api/scans'
$env:VITE_DJANGO_API_BASE_URL = '/api'
Push-Location (Join-Path $Work 'cabinet')
try {
  npm ci
  if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
  npm test
  if ($LASTEXITCODE -ne 0) { throw 'Cabinet test suite failed.' }
  npm run build -- --outDir (Join-Path $Payload 'cabinet\dist')
  if ($LASTEXITCODE -ne 0) { throw 'Cabinet production build failed.' }
  $ViteVersion = node -p "require('./node_modules/vite/package.json').version"
} finally {
  Pop-Location
  Get-ChildItem Env: | Where-Object { $_.Name -like 'VITE_*' } | ForEach-Object { Remove-Item "Env:$($_.Name)" }
  foreach ($Name in $InheritedViteEnv.Keys) { Set-Item "Env:$Name" $InheritedViteEnv[$Name] }
  if ($null -ne $InheritedDeviceApiKey) { Set-Item Env:DEVICE_API_KEY $InheritedDeviceApiKey }
}
$BuiltBundle = Get-ChildItem -LiteralPath (Join-Path $Payload 'cabinet\dist\assets') -Filter '*.js' -File
foreach ($Pattern in @('X-API-Key', 'BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY', 'https?://[^"'' ]+:[^"'' ]+@')) {
  if (Select-String -LiteralPath $BuiltBundle.FullName -Pattern $Pattern -Quiet) { throw "Credential-like content found in built JavaScript: $Pattern" }
}
Push-Location (Join-Path $Work 'pi_service')
$env:PYTHONPATH = Join-Path $Work 'pi_service'
& (Join-Path $Repo '.venv\Scripts\python.exe') -B run_identity_tests.py
if ($LASTEXITCODE -ne 0) { throw 'Mocked Pi identity suite failed.' }
Remove-Item Env:\PYTHONPATH
Pop-Location
```

Copy this explicit runtime/test allowlist from the clean checkout into `$Payload\pi_service`. It covers modules imported by the service and the runner's fixed test list. Do not copy backups, `nfc_service.py.before-*`, `test_esp32_handshake.py`, environment files, or the whole repository:

```powershell
$PiFiles = @(
  'nfc_service.py',
  'motor_controller.py',
  'motor_identity.py',
  'motor_recovery.py',
  'password_reset_service.py',
  'reader_adapters.py',
  'workflow_timing.py',
  'requirements.txt',
  'run_identity_tests.py',
  'test_motor_controller.py',
  'test_motor_recovery.py',
  'test_nfc_service.py',
  'test_password_reset_service.py',
  'test_motor_identity.py',
  'test_motor_connection.py'
)
foreach ($Relative in $PiFiles) {
  $Source = Join-Path (Join-Path $Work 'pi_service') $Relative
  if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "Missing release input: $Relative" }
  $Target = Join-Path (Join-Path $Payload 'pi_service') $Relative
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Target) | Out-Null
  Copy-Item -LiteralPath $Source -Destination $Target
}
```

Generate a manifest from the completed payload, then checksums and the archive:

```powershell
$ManifestFiles = Get-ChildItem -LiteralPath $Payload -File -Recurse |
  Sort-Object FullName |
  ForEach-Object {
    [ordered]@{
      path = $_.FullName.Substring($Payload.Length + 1).Replace('\', '/')
      sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant()
    }
  }
$Manifest = [ordered]@{
  schema_version = 1
  release_id = $ReleaseId
  source_commit = $Commit
  activation_status = 'UNAPPROVED: Linux staging tests pending; activation prohibited'
  linux_staging_tests = 'NOT_RUN'
  built_utc = (Get-Date).ToUniversalTime().ToString('o')
  node = (node --version)
  npm = (npm --version)
  vite = $ViteVersion
  python = ((& (Join-Path $Repo '.venv\Scripts\python.exe') --version) -join '')
  build_command = 'npm ci; npm test; npm run build -- --outDir <payload>/cabinet/dist'
  cabinet_package_lock_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $Work 'cabinet\package-lock.json')).Hash.ToLowerInvariant()
  pi_requirements_sha256 = (Get-FileHash -Algorithm SHA256 (Join-Path $Work 'pi_service\requirements.txt')).Hash.ToLowerInvariant()
  files = $ManifestFiles
}
$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)
$ManifestJson = $Manifest | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText((Join-Path $Payload 'manifest.json'), $ManifestJson, $Utf8NoBom)

$ChecksumLines = Get-ChildItem -LiteralPath $Payload -File -Recurse |
  Sort-Object FullName |
  ForEach-Object {
    $Relative = $_.FullName.Substring($Payload.Length + 1).Replace('\', '/')
    $Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant()
    "$Hash  $Relative"
  }
[System.IO.File]::WriteAllText((Join-Path $Payload 'SHA256SUMS'), (($ChecksumLines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
tar -czf $Archive -C $Payload .
if ($LASTEXITCODE -ne 0) { throw 'Archive creation failed.' }
Get-FileHash -Algorithm SHA256 -LiteralPath $Archive
```

The manifest hashes the payload before the manifest exists; `SHA256SUMS` includes the manifest. The archive hash covers both. Record exact installed Python package versions from the staging interpreter as staging evidence; do not install or upgrade packages in the commissioned virtualenv. Transfer the archive and separately recorded hash using the approved authenticated account. Never place secrets in the artifact.

## Linux Staging

Stage into a new release directory, never over the active release. Verify the archive hash before extraction and every checksum afterward. Do not install dependencies into the commissioned virtualenv.

```bash
set -euo pipefail
RELEASE='<reviewed-commit-and-build-id>'
EXPECTED_ARCHIVE_SHA256='<recorded-out-of-band-sha256>'
ARCHIVE="/home/taptrack/$RELEASE.tar.gz"
RELEASE_ROOT=/home/taptrack/taptrack-releases
RELEASE_DIR="$RELEASE_ROOT/$RELEASE"
ACTIVE_PYTHON=/home/taptrack/tap-track/pi_service/.venv/bin/python
TEST_ROOT=$(sudo -u taptrack mktemp -d "/tmp/taptrack-tests-$RELEASE.XXXXXX")
trap 'sudo -u taptrack rm -rf -- "$TEST_ROOT"' EXIT
printf '%s  %s\n' "$EXPECTED_ARCHIVE_SHA256" "$ARCHIVE" | sha256sum --check -
test ! -e "$RELEASE_DIR" && test ! -L "$RELEASE_DIR"
sudo install -d -o taptrack -g taptrack -m 0750 "$RELEASE_ROOT" "$RELEASE_DIR"
sudo -u taptrack tar -xzf "$ARCHIVE" -C "$RELEASE_DIR"
cd "$RELEASE_DIR"
sha256sum --check SHA256SUMS
sudo chown -R root:taptrack "$RELEASE_DIR"
sudo find "$RELEASE_DIR" -type d -exec chmod 0550 {} +
sudo find "$RELEASE_DIR" -type f -exec chmod 0440 {} +
sudo -u taptrack "$ACTIVE_PYTHON" -m pip check
sudo -u taptrack env -u TAPTRACK_MOTOR_STATE_PATH -u TAPTRACK_MOTOR_SERIAL_DEVICE \
  TAPTRACK_NFC_DB_PATH="$TEST_ROOT/nfc-events.sqlite3" PYTHONPATH="$RELEASE_DIR/pi_service" \
  "$ACTIVE_PYTHON" -B "$RELEASE_DIR/pi_service/run_identity_tests.py"
```

Keep one Bash session open through both test blocks so the temporary directory and cleanup trap remain active. The runner injects a failing `serial.Serial` stub, directs default SQLite use to `TEST_ROOT`, unsets the persistent motor journal/device overrides, and loads a fixed mocked suite. Controller tests use temporary journal files or test doubles; socket tests bind only temporary paths. Do not use unittest discovery or run `test_esp32_handshake.py`. On Linux, run all five socket tests explicitly as well as the full suite:

```bash
cd "$RELEASE_DIR/pi_service"
sudo -u taptrack env -u TAPTRACK_MOTOR_STATE_PATH -u TAPTRACK_MOTOR_SERIAL_DEVICE \
  TAPTRACK_NFC_DB_PATH="$TEST_ROOT/nfc-events.sqlite3" PYTHONPATH="$PWD" \
  "$ACTIVE_PYTHON" -B -m unittest -v test_motor_recovery.MotorRecoverySocketTests
sudo -u taptrack env -u TAPTRACK_MOTOR_STATE_PATH -u TAPTRACK_MOTOR_SERIAL_DEVICE \
  TAPTRACK_NFC_DB_PATH="$TEST_ROOT/nfc-events.sqlite3" PYTHONPATH="$PWD" \
  "$ACTIVE_PYTHON" -B run_identity_tests.py
```

The tests must use mocks and temporary local Unix sockets only; no physical serial port, motor, production DB, or ESP32 may be contacted. The explicit `env -u` options plus the unique `TEST_ROOT` make default database use temporary and prevent the suite from reading or writing service journal/device paths.

## Read-Only Preflight and Backups

Run as `taptrack` where possible. Confirm paths from live `systemctl show`, process arguments, and the active NFC process; stop if anything differs. Do not dump environment files or full Nginx config to shared logs.
Run the preflight and backup blocks in one Bash shell so `RELEASE` and `BACKUP` stay defined.

```bash
set -euo pipefail
RELEASE='<reviewed-commit-and-build-id>'
BACKUP="/var/backups/taptrack-paired/$RELEASE"
sudo test ! -e "$BACKUP" && sudo test ! -L "$BACKUP"
sudo install -d -o root -g root -m 0700 "$BACKUP"
PREFIX=/home/taptrack/tap-track-clean/cabinet
NGINX_CONF="$PREFIX/deploy/nginx.conf"
LIVE_DIST="$PREFIX/dist"
NFC_SOURCE=/home/taptrack/tap-track-clean/pi_service
NFC_POINTER="$NFC_SOURCE/release-current"
EXPECTED_OLD_NFC=/home/taptrack/taptrack-releases/4bec237b162cb2d97304744a86aaa4bc00c770b7/pi_service
systemctl is-enabled taptrack-nfc.service taptrack-cabinet.service
systemctl is-active taptrack-nfc.service taptrack-cabinet.service
systemctl show taptrack-nfc.service -p User -p WorkingDirectory -p ExecStart -p EnvironmentFiles -p StateDirectory -p DropInPaths
systemctl show taptrack-cabinet.service -p User -p WorkingDirectory -p ExecStart
readlink -f "$NFC_POINTER"
test "$(readlink -f "$NFC_POINTER")" = "$EXPECTED_OLD_NFC"
test -d "$LIVE_DIST" && test ! -L "$LIVE_DIST"
sudo -u taptrack /usr/sbin/nginx -t -p "$PREFIX/" -c "$NGINX_CONF"
```

Inspect the Cabinet unit's Nginx master and confirm it uses the prefix/config above. There are two masters; never signal or stop the unrelated one. Verify the running NFC process environment and `/nfc/status` both show actuation disabled and the controller disarmed. Abort if the inhibit is not false; do not edit the inhibit file or any motor setting. Read only the required process values without printing other environment entries:

```bash
PID=$(systemctl show taptrack-nfc.service -p MainPID --value)
sudo python3 - "$PID" <<'PY'
import sys
with open(f'/proc/{sys.argv[1]}/environ', 'rb') as stream:
  values = dict(item.split(b'=', 1) for item in stream.read().split(b'\0') if b'=' in item)
for key in (b'TAPTRACK_NFC_DB_PATH', b'TAPTRACK_MOTOR_STATE_PATH', b'TAPTRACK_MOTOR_ACTUATION_ENABLED'):
  value = values.get(key)
  print(key.decode(), value.decode() if value else '<unset>')
PY
```

If `TAPTRACK_MOTOR_STATE_PATH` is unset, the default journal is `/var/lib/taptrack/motor-state.json`. Confirm it exists or record its absence; do not initialize it.

Before maintenance, save the effective TapTrack units, drop-in/environment-file path listings, and effective Nginx configuration under the root-only backup. Review `ssl_certificate`, `ssl_certificate_key`, `auth_basic_user_file`, and `include` directives locally; add their referenced existing files to `PRESERVED_FILES` below. Do not print these backup files or environment-file contents into shared logs.

```bash
sudo install -d -o root -g root -m 0700 "$BACKUP/config"
for UNIT in taptrack-nfc.service taptrack-cabinet.service; do
  sudo systemctl cat "$UNIT" 2>&1 | sudo tee "$BACKUP/config/$UNIT.effective.txt" >/dev/null
  sudo systemctl show "$UNIT" -p FragmentPath -p DropInPaths -p EnvironmentFiles \
    | sudo tee "$BACKUP/config/$UNIT.paths.txt" >/dev/null
done
sudo -u taptrack /usr/sbin/nginx -T -p "$PREFIX/" -c "$NGINX_CONF" 2>&1 \
  | sudo tee "$BACKUP/config/nginx-effective.txt" >/dev/null
sudo install -d -o root -g root -m 0700 "$BACKUP/config/systemd" "$BACKUP/config/files"
for UNIT in taptrack-nfc.service taptrack-cabinet.service; do
  while IFS= read -r FILE; do
    if [[ -f "$FILE" ]]; then sudo cp -a --parents -- "$FILE" "$BACKUP/config/systemd"; fi
  done < <(
    systemctl show "$UNIT" -p FragmentPath --value
    systemctl show "$UNIT" -p DropInPaths --value | tr ' ' '\n'
  )
done

PRESERVED_FILES=(
  /etc/systemd/system/taptrack-nfc.service
  /etc/systemd/system/taptrack-cabinet.service
  /home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf
  /home/taptrack/tap-track-clean/cabinet/deploy/nginx-workflow-ingress.conf
  /etc/taptrack/nginx/kiosk.htpasswd
  /etc/taptrack/nfc.env
  /home/taptrack/tap-track/pi_service/nfc-service.env
  /etc/systemd/system/taptrack-nfc.service.d/bench-actuation-inhibit.env
  /etc/taptrack/nfc-release-inhibit.env
  /etc/taptrack/workflow-ingress.env
  /home/taptrack/.config/labwc/autostart
  # Append verified TLS cert/key and any additional active include/env files here.
)
for FILE in "${PRESERVED_FILES[@]}"; do
  [[ "$FILE" == \#* ]] && continue
  sudo test -f "$FILE"
  sudo cp -a --parents -- "$FILE" "$BACKUP/config/files"
done
sudo chmod -R go-rwx "$BACKUP/config"
```

Schedule maintenance, stop accepting Cabinet workflows, and confirm no workflow/recovery request is in flight. Stop only the two TapTrack systemd services. Read and verify actual DB and journal paths before backup. Once NFC is stopped, copy the DB and any `-wal`/`-shm` sidecars together; copy the journal and record if it is absent. Keep backups root-readable only.

```bash
sudo systemctl stop taptrack-cabinet.service
sudo systemctl stop taptrack-nfc.service
sudo install -d -o root -g root -m 0700 "$BACKUP/data"
```

After confirming actual paths from the stopped service's recorded environment, copy the DB, existing SQLite sidecars, and journal into `$BACKUP`, then hash the copies. Do not copy DB files while NFC is running. Do not move, truncate, initialize, or restore over live data.

```bash
DB_PATH='<verified-active-sqlite-path>'
JOURNAL_PATH='<verified-active-motor-journal-path>'
sudo cp -a -- "$DB_PATH" "$BACKUP/data/"
for SUFFIX in -wal -shm; do
  if sudo test -f "$DB_PATH$SUFFIX"; then sudo cp -a -- "$DB_PATH$SUFFIX" "$BACKUP/data/"; fi
done
if sudo test -f "$JOURNAL_PATH"; then
  sudo cp -a -- "$JOURNAL_PATH" "$BACKUP/data/"
else
  printf '%s\n' 'Journal file absent before activation; no file was created.' | sudo tee "$BACKUP/data/journal-absent.txt" >/dev/null
fi
sudo find "$BACKUP" -type f -exec sha256sum {} \; | sudo tee "$BACKUP/SHA256SUMS"
```

## Activation Without Nginx Configuration Changes

Keep both services stopped and the inhibit effective during pointer changes. Preserve HTTPS origin/certificate, Basic Auth, systemd units, environment files, workflow ingress, and kiosk autostart.

Atomically update the existing NFC pointer to the new `pi_service` directory:

```bash
set -euo pipefail
RELEASE='<reviewed-commit-and-build-id>'
RELEASE_DIR="/home/taptrack/taptrack-releases/$RELEASE"
NFC_SOURCE=/home/taptrack/tap-track-clean/pi_service
NFC_NEXT="$NFC_SOURCE/.release-$RELEASE"
test ! -e "$NFC_NEXT" && test ! -L "$NFC_NEXT"
sudo -u taptrack ln -s "$RELEASE_DIR/pi_service" "$NFC_NEXT"
sudo -u taptrack mv -Tf "$NFC_NEXT" "$NFC_SOURCE/release-current"
```

For the first Cabinet pointer conversion, preserve the current real `dist` as a named snapshot. Do not call it a compatible rollback until the candidate NFC has passed the staged compatibility smoke test. Install a symlink at the same `dist` path, preserving Nginx's configured root:

```bash
set -euo pipefail
RELEASE='<reviewed-commit-and-build-id>'
PREFIX=/home/taptrack/tap-track-clean/cabinet
LIVE_DIST="$PREFIX/dist"
RELEASE_DIST="/home/taptrack/taptrack-releases/$RELEASE/cabinet/dist"
LEGACY_DIST="$PREFIX/dist.legacy-$RELEASE"
NEXT_LINK="$PREFIX/.dist-$RELEASE"
test -d "$LIVE_DIST" && test ! -L "$LIVE_DIST"
test -d "$RELEASE_DIST"
test ! -e "$LEGACY_DIST" && test ! -e "$NEXT_LINK" && test ! -L "$NEXT_LINK"
sudo mv -- "$LIVE_DIST" "$LEGACY_DIST"
sudo -u taptrack ln -s "$RELEASE_DIST" "$NEXT_LINK"
sudo mv -T -- "$NEXT_LINK" "$LIVE_DIST"
test -L "$LIVE_DIST"
test "$(readlink -f "$LIVE_DIST")" = "$RELEASE_DIST"
```

The first directory-to-link conversion has a brief missing-path interval; the Cabinet service is stopped. If the operation fails before the new symlink exists, keep the service stopped and restore the preserved real directory:

```bash
if [[ ! -e "$LIVE_DIST" && ! -L "$LIVE_DIST" && -d "$LEGACY_DIST" ]]; then
  sudo mv -- "$LEGACY_DIST" "$LIVE_DIST"
fi
```

For future releases, use a temporary symlink and `mv -Tf` to atomically replace the existing `dist` symlink. Never edit `nginx.conf` to point at a versioned path.

## Activation Verification

Start NFC first, verify the pointer, status, and cursor API, then start only the Cabinet systemd service. Keep actuation disabled:

```bash
sudo systemctl start taptrack-nfc.service
sudo systemctl is-active --quiet taptrack-nfc.service
RELEASE='<reviewed-commit-and-build-id>'
test "$(readlink -f /home/taptrack/tap-track-clean/pi_service/release-current)" = "/home/taptrack/taptrack-releases/$RELEASE/pi_service"
curl --fail --silent --show-error http://127.0.0.1:5001/nfc/status | python3 -c 'import json,sys; m=json.load(sys.stdin)["motor"]; assert m["actuation_enabled"] is False and m["armed"] is False'
curl --fail --silent --show-error 'http://127.0.0.1:5001/api/scans?tail=1' | python3 -c 'import json,sys; p=json.load(sys.stdin); assert p["events"] == [] and type(p["next_cursor"]) is int and p["has_more"] is False'
curl --fail --silent --show-error 'http://127.0.0.1:5001/api/scans?after=0&limit=50'
sudo systemctl start taptrack-cabinet.service
sudo systemctl is-active --quiet taptrack-cabinet.service
sudo -u taptrack /usr/sbin/nginx -t -p /home/taptrack/tap-track-clean/cabinet/ -c /home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf
test "$(readlink -f /home/taptrack/tap-track-clean/cabinet/dist)" = "/home/taptrack/taptrack-releases/$RELEASE/cabinet/dist"
test -s /home/taptrack/tap-track-clean/cabinet/dist/index.html
python3 - /home/taptrack/tap-track-clean/cabinet/dist <<'PY'
from html.parser import HTMLParser
from pathlib import Path
import sys
from urllib.parse import urlsplit

root = Path(sys.argv[1]).resolve()
references = {'favicon.svg', 'icons.svg', 'logo1.png'}
class AssetParser(HTMLParser):
    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in {'src', 'href'} and value:
                path = urlsplit(value).path
                if path.startswith('/assets/') or path in {'/favicon.svg', '/icons.svg', '/logo1.png'}:
                    references.add(path.lstrip('/'))

AssetParser().feed((root / 'index.html').read_text(encoding='utf-8'))
missing = [item for item in sorted(references) if not (root / item).is_file()]
if missing:
    raise SystemExit(f'Missing Cabinet assets: {missing}')
print(f'Verified {len(references)} local Cabinet assets.')
PY
CABINET_ORIGIN=https://192.168.1.45:5177
CABINET_USER='<existing-kiosk-username>'
curl --fail --silent --show-error --user "$CABINET_USER" \
  --output "$BACKUP/data/cabinet-index.html" "$CABINET_ORIGIN/"
cmp --silent "$BACKUP/data/cabinet-index.html" \
  "/home/taptrack/taptrack-releases/$RELEASE/cabinet/dist/index.html"
```

Check tail JSON is empty with an integer `next_cursor` and `has_more: false`; ordinary polls use `after`/`limit=50`. `curl --user "$CABINET_USER"` prompts for the existing Basic Auth password; do not put it in shell history. In the authenticated Cabinet browser, confirm the index and every referenced JS/CSS request return successfully. Confirm certificate, origin, authentication, systemd user, and Nginx config/prefix are unchanged. Verify the initial tail request then `after` polling; do not actuate the cabinet.

Verify the active NFC process still has actuation false and the controller disarmed. Verify DB path/history and journal path/content remain present and unchanged by deployment.

## Reboot Check and Fail-Safe Recovery

Reboot verification is a separate approved maintenance action. With the inhibit still effective, reboot only in the approved window. After SSH reconnects, run:

```bash
set -euo pipefail
RELEASE='<reviewed-commit-and-build-id>'
DB_PATH='<verified-active-sqlite-path>'
JOURNAL_PATH='<verified-active-motor-journal-path>'
systemctl is-enabled taptrack-nfc.service taptrack-cabinet.service
systemctl is-active --quiet taptrack-nfc.service taptrack-cabinet.service
test "$(readlink -f /home/taptrack/tap-track-clean/pi_service/release-current)" = "/home/taptrack/taptrack-releases/$RELEASE/pi_service"
test "$(readlink -f /home/taptrack/tap-track-clean/cabinet/dist)" = "/home/taptrack/taptrack-releases/$RELEASE/cabinet/dist"
sudo -u taptrack /usr/sbin/nginx -t -p /home/taptrack/tap-track-clean/cabinet/ -c /home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf
test -s /home/taptrack/tap-track-clean/cabinet/dist/index.html
test -f "$DB_PATH"
if [[ -f "$JOURNAL_PATH" ]]; then test -s "$JOURNAL_PATH"; fi
curl --fail --silent --show-error http://127.0.0.1:5001/nfc/status | python3 -c 'import json,sys; m=json.load(sys.stdin)["motor"]; assert m["actuation_enabled"] is False and m["armed"] is False'
curl --fail --silent --show-error 'http://127.0.0.1:5001/api/scans?tail=1' | python3 -c 'import json,sys; p=json.load(sys.stdin); assert p["events"] == [] and type(p["next_cursor"]) is int and p["has_more"] is False'
```

Then verify the original HTTPS/auth/certificate behavior in the Cabinet browser and confirm the DB event history and journal state against the protected pre-deployment record. Do not compare a live journal byte-for-byte if normal startup safely advances its status; verify its path and preserved state instead.

Never automatically roll back to NFC release `4bec237b162cb2d97304744a86aaa4bc00c770b7`. Before activation, identify and independently test a compatible paired fallback. A fallback is valid only if its NFC tail contract matches its Cabinet cursor implementation and the exact pair passes the same mocked and staging smoke tests. The preserved real `dist` snapshot is not a fallback by itself.

If activation/reboot verification fails and no independently verified compatible pair exists, keep actuation inhibited, stop only `taptrack-cabinet.service` and `taptrack-nfc.service`, preserve DB/journal and candidate files, and leave the system unavailable for operator diagnosis. Do not switch to `4bec237...`, delete data, or alter Nginx/security settings. If a verified pair exists, stop both TapTrack services, atomically switch both references, verify checksums, and start NFC then Cabinet. Never stop or signal the unrelated Nginx master.

## Permanent Repository-to-Pi Rule

Every release originates from one reviewed clean Git commit and produces one immutable paired artifact. Compare the complete commissioned source inventory with tracked repository source and classify every difference. Run the explicit mocked Pi suite, Linux AF_UNIX recovery tests, complete Cabinet suite, and production build. Record the commit, tool versions, manifest, and checksums. Missing files or unexplained differences block packaging. Deploy only the artifact that passed staging; never copy selected working-tree files manually, package from a dirty tree, overwrite a version directory, reuse a release ID, or infer live paths from templates. Preserve DB, journal, Nginx root, security configuration, and actuation inhibit independently of code releases.