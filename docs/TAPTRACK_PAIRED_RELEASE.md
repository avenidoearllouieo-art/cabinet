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

Use the full reviewed commit SHA followed by a unique build suffix such as `-rc3` as the release ID; retain the unsuffixed source SHA in the manifest. A retry must use a new suffix and archive path. Never overwrite or reuse a release directory. One immutable archive contains:

- `cabinet/dist/`, built with `npm ci` from the exact committed lockfile.
- NFC runtime modules and requirements required by `nfc_service.py`.
- The explicit mocked identity runner, its six test modules, and `reconcile_motor_identity.py`, imported by the motor identity tests. The packaging tool audits the local import closure and external requirements. Never include or run the physical `test_esp32_handshake.py` diagnostic.
- `manifest.json`: release ID, source commit, explicit unapproved activation status, Linux test status, package-lock hash, Node/npm/Vite versions, build command, and hashes for every payload file.
- `SHA256SUMS` for every payload file except the checksum file itself. Record the archive SHA-256 separately through a trusted channel.
- `cabinet/deploy/nginx-workflow-ingress.conf`: the versioned workflow ingress include. It is packaged for a separately reviewed install, not automatically installed or activated.

Exclude credentials, `.env` files, `.npmrc`, API keys, `node_modules`, virtual environments, databases/sidecars, media, motor journal/state, runtime sockets, firmware, generated release-output from Git, and obsolete backup sources. The tracked `cabinet/.env.production` contains public same-origin paths according to `cabinet/README.md`; it is still quarantined from build input and never copied. The packaging tool quarantines every non-example `.env*` file and every `.npmrc` in the disposable checkout, restores them in `finally`, and logs paths only. It also removes inherited credential-like variables and all `VITE_*`, `DEVICE_API_KEY`, and `TAPTRACK_*` values from child processes; only explicit non-secret proxy paths are supplied. Never print environment contents. If a credential is found in a tracked file or build output, stop and rotate it separately. The manifest is not a signature. The workflow include references protected `kiosk-access.conf`, `workflow-proxy-header.conf`, and `kiosk.htpasswd` files; they are not release payloads and must be preserved from trusted protected backups. Stop if missing; do not infer their contents.

## Clean-Commit Build

Run after all three commits are complete. Create a detached clean worktree at the exact final commit. Keep the output directory outside that worktree so generated artifacts are never staged. The version-controlled tool runs the complete Cabinet suite and mocked Pi suite, audits the import/requirements closure, builds the Cabinet, packages the explicit allowlist, extracts and tests the archive independently of the repository, and refuses to overwrite an existing version. It quarantines and restores `.env*` and `.npmrc` files in the disposable checkout without reading or logging their values.

```powershell
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path '.').Path
$Commit = '<full-commit-sha>'
$Work = Join-Path $env:TEMP "taptrack-clean-$Commit"
$Output = Join-Path $Repo 'release-output'
$Python = Join-Path $Repo '.venv\Scripts\python.exe'
$ReleaseId = "$Commit-rc3"
$Archive = Join-Path $Output "taptrack-paired-$ReleaseId.tar.gz"
if (Test-Path -LiteralPath $Work) { throw 'Clean worktree path already exists.' }
git worktree add --detach $Work $Commit
if ($LASTEXITCODE -ne 0) { throw 'Could not create clean worktree.' }
if (git -C $Work status --porcelain --untracked-files=all) { throw 'Worktree is not clean.' }
& $Python (Join-Path $Work 'tools\taptrack_paired_release.py') build `
  --source $Work --output-directory $Output --python $Python --suffix rc3
if ($LASTEXITCODE -ne 0) { throw 'Candidate build or extracted-artifact validation failed.' }
& $Python (Join-Path $Work 'tools\taptrack_paired_release.py') validate `
  --archive $Archive --python $Python
if ($LASTEXITCODE -ne 0) { throw 'Independent extracted-artifact validation failed.' }
Get-FileHash -Algorithm SHA256 -LiteralPath $Archive
```

The tool owns the Pi runtime/test allowlist and rejects missing local imports or external dependencies absent from `requirements.txt`. It includes `reconcile_motor_identity.py`, but never includes backup sources or `test_esp32_handshake.py`. It emits `manifest.json`, hashes every payload file in the manifest, and writes `SHA256SUMS` for every file except itself. The archive SHA-256 is written to the adjacent `.sha256` sidecar. Its exact archive filename is `taptrack-paired-<release-id>.tar.gz`; use that same filename for transfer and staging. The manifest records Windows/source test results but always leaves Linux staging as `NOT_RUN` and activation `UNAPPROVED_PENDING_LINUX_TESTS`. The manifest is not a signature. Never transfer or place secrets in the artifact.

## Linux Staging

Stage into a new release directory, never over the active release. The archive uses the exact local filename `taptrack-paired-$RELEASE.tar.gz`; preserve it unchanged during transfer. Verify its out-of-band hash before extraction and every payload checksum afterward. Do not install dependencies into the commissioned virtualenv. Staging tests run in an OS-level systemd sandbox with private devices, network, and `/tmp`, read-only source/venv mounts, a writable temporary test root, and service data/config paths inaccessible.

```bash
set -euo pipefail
RELEASE='<full-commit-sha-rc3>'
EXPECTED_ARCHIVE_SHA256='<recorded-out-of-band-sha256>'
ARCHIVE="/home/taptrack/taptrack-paired-$RELEASE.tar.gz"
RELEASE_ROOT=/home/taptrack/taptrack-releases
RELEASE_DIR="$RELEASE_ROOT/$RELEASE"
ACTIVE_VENV=/home/taptrack/tap-track/pi_service/.venv
ACTIVE_PYTHON="$ACTIVE_VENV/bin/python"
TEST_ROOT="/var/tmp/taptrack-tests-$RELEASE"
printf '%s  %s\n' "$EXPECTED_ARCHIVE_SHA256" "$ARCHIVE" | sha256sum --check -
test ! -e "$RELEASE_DIR" && test ! -L "$RELEASE_DIR"
sudo install -d -o root -g taptrack -m 0750 "$RELEASE_ROOT" "$RELEASE_DIR"
sudo tar --no-same-owner --no-same-permissions -xzf "$ARCHIVE" -C "$RELEASE_DIR"
(
  cd "$RELEASE_DIR"
  sha256sum --strict -c SHA256SUMS
)
python3 - "$RELEASE_DIR/manifest.json" "$RELEASE" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
assert manifest['release_id'] == sys.argv[2]
assert manifest['activation_status'] == 'UNAPPROVED_PENDING_LINUX_TESTS'
assert manifest['linux_staging_tests']['status'] == 'NOT_RUN'
print('Manifest identity and unapproved status verified.')
PY
sudo chown -R root:taptrack "$RELEASE_DIR"
sudo find "$RELEASE_DIR" -type d -exec chmod 0550 {} +
sudo find "$RELEASE_DIR" -type f -exec chmod 0440 {} +
sudo install -d -o taptrack -g taptrack -m 0700 "$TEST_ROOT"

sudo systemd-run --wait --pipe --collect \
  --unit="taptrack-rc-$RELEASE-tests" \
  --service-type=exec \
  --property=User=taptrack \
  --property=Group=taptrack \
  --property=PrivateDevices=yes \
  --property=PrivateNetwork=yes \
  --property=PrivateTmp=yes \
  --property=ProtectSystem=strict \
  --property=ProtectHome=tmpfs \
  --property=NoNewPrivileges=yes \
  --property=RestrictAddressFamilies="AF_UNIX AF_INET" \
  --property=RuntimeMaxSec=10min \
  --property="BindReadOnlyPaths=$ACTIVE_VENV $RELEASE_DIR" \
  --property="ReadWritePaths=$TEST_ROOT" \
  --property="InaccessiblePaths=-/var/lib/taptrack -/run/taptrack -/run/taptrack-cabinet -/etc/taptrack -/home/taptrack/.ssh -/home/taptrack/.config" \
  /usr/bin/env -i PATH=/usr/bin:/bin HOME=/tmp LANG=C.UTF-8 \
  /bin/bash -c '
    set -euo pipefail
    ACTIVE_PYTHON="$1"
    RELEASE_DIR="$2"
    TEST_ROOT="$3"
    TEST_DIR=$(mktemp -d "$TEST_ROOT/worker.XXXXXX")
    trap '\''rm -rf -- "$TEST_DIR"'\'' EXIT
    export PYTHONPATH="$RELEASE_DIR/pi_service"
    export TAPTRACK_NFC_DB_PATH="$TEST_DIR/nfc-events.sqlite3"
    cd "$RELEASE_DIR/pi_service"
    "$ACTIVE_PYTHON" -B -m pip check
    "$ACTIVE_PYTHON" -B -m unittest -v test_motor_recovery.MotorRecoverySocketTests
    "$ACTIVE_PYTHON" -B run_identity_tests.py
  ' bash "$ACTIVE_PYTHON" "$RELEASE_DIR" "$TEST_ROOT"
```

The systemd sandbox starts with an empty environment and cannot access the production DB, persistent motor journal, service runtime directories, environment files, SSH files, host network, or physical devices. `PrivateNetwork=yes` still permits the suite's loopback-only HTTP fakes; only `AF_UNIX` and `AF_INET` are allowed. The test runner replaces `serial.Serial` with a failing stub. Its database and any socket/journal fixtures live under the per-run temporary directory, removed by the trap. Require `pip check`, all five `MotorRecoverySocketTests`, and the complete fixed mocked suite to pass. Do not use unittest discovery or run `test_esp32_handshake.py`. These staging results do not authorize activation; the artifact manifest remains unapproved until a separately reviewed release process records the Linux gate and explicit approval.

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
sudo find "$BACKUP/config" -type d -exec chmod 0700 {} +
sudo find "$BACKUP/config" -type f -exec chmod 0600 {} +
```

Schedule maintenance and stop accepting Cabinet workflows. Before software maintenance, physically disconnect and lock out motor power at the motor supply, then independently verify that the motor cannot move. Keep physical power isolated for all staging, activation checks, and reboot verification; software inhibit alone is not maintenance isolation. Confirm no workflow/recovery request is in flight. Persistently mask and stop only the two TapTrack services so a reboot during maintenance cannot restart them. Read and verify actual DB and journal paths before backup. Once NFC is stopped, copy the DB and any `-wal`/`-shm` sidecars together; copy the journal and record if it is absent. Keep every backup directory root-owned mode `0700` and every backup file root-owned mode `0600`.

```bash
sudo systemctl mask --now taptrack-cabinet.service taptrack-nfc.service
systemctl is-enabled taptrack-cabinet.service taptrack-nfc.service
systemctl is-active taptrack-cabinet.service taptrack-nfc.service || true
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
sudo bash -euo pipefail -c '
  cd "$1"
  umask 077
  find . -type f ! -name SHA256SUMS ! -name .SHA256SUMS.tmp -print0 \
    | sort -z \
    | xargs -0 -r sha256sum > .SHA256SUMS.tmp
  mv .SHA256SUMS.tmp SHA256SUMS
  find . -type d -exec chmod 0700 {} +
  find . -type f -exec chmod 0600 {} +
' bash "$BACKUP"
sudo test "$(sudo stat -c '%a:%U:%G' "$BACKUP")" = '700:root:root'
sudo test "$(sudo stat -c '%a:%U:%G' "$BACKUP/SHA256SUMS")" = '600:root:root'
```

`SHA256SUMS` is created after enumerating the other backup files and is explicitly excluded from its own input. It is not self-hashed. Verify the list with `cd "$BACKUP" && sha256sum --strict -c SHA256SUMS`; do not print DB, event, or journal contents.

## Activation Without Nginx Configuration Changes

Keep both services persistently masked and stopped, the motor power physically isolated, and the actuation inhibit effective during pointer changes. Preserve HTTPS origin/certificate, Basic Auth, systemd units, environment files, workflow ingress, and kiosk autostart. Do not unmask services until Linux staging tests pass and activation receives separate approval.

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

Only after Linux staging passes and a separate activation approval is recorded may services be unmasked. Keep physical motor power disconnected and actuation disabled. Every readiness loop below is bounded; on any failure, the trap persistently masks and stops both services so a reboot cannot restart them:

```bash
set -euo pipefail
RELEASE='<full-commit-sha-rc3>'
LOCAL_INDEX=''
fail_safe() {
  local exit_code=$?
  trap - ERR INT TERM
  sudo systemctl mask --now taptrack-cabinet.service taptrack-nfc.service || true
  if [[ -n "$LOCAL_INDEX" ]]; then rm -f -- "$LOCAL_INDEX"; fi
  if [[ "$exit_code" -eq 0 ]]; then exit_code=1; fi
  exit "$exit_code"
}
wait_active() {
  local unit="$1"
  for attempt in $(seq 1 30); do
    systemctl is-active --quiet "$unit" && return 0
    sleep 1
  done
  echo "Timed out waiting for $unit to become active." >&2
  return 1
}
wait_http() {
  local url="$1"
  shift
  for attempt in $(seq 1 30); do
    if curl --fail --silent --show-error --connect-timeout 2 --max-time 5 "$@" \
      --output /dev/null "$url"; then
      return 0
    fi
    sleep 1
  done
  echo "Timed out waiting for local endpoint readiness." >&2
  return 1
}
trap fail_safe ERR INT TERM
sudo systemctl unmask taptrack-cabinet.service taptrack-nfc.service
sudo systemctl start taptrack-nfc.service
wait_active taptrack-nfc.service
test "$(readlink -f /home/taptrack/tap-track-clean/pi_service/release-current)" = "/home/taptrack/taptrack-releases/$RELEASE/pi_service"
wait_http http://127.0.0.1:5001/nfc/status
curl --fail --silent --show-error --connect-timeout 2 --max-time 5 \
  http://127.0.0.1:5001/nfc/status \
  | python3 -c 'import json,sys; m=json.load(sys.stdin)["motor"]; assert m["actuation_enabled"] is False and m["armed"] is False'

# Tail establishes the cursor without returning historical scan contents.
TAIL_JSON=$(curl --fail --silent --show-error --connect-timeout 2 --max-time 5 \
  'http://127.0.0.1:5001/api/scans?tail=1')
CURSOR=$(printf '%s' "$TAIL_JSON" | python3 -c 'import json,sys; p=json.load(sys.stdin); assert p["events"] == [] and type(p["next_cursor"]) is int and p["has_more"] is False; print(p["next_cursor"])')
NEXT_JSON=$(curl --fail --silent --show-error --connect-timeout 2 --max-time 5 \
  "http://127.0.0.1:5001/api/scans?after=$CURSOR&limit=50")
printf '%s' "$NEXT_JSON" | python3 -c 'import json,sys; p=json.load(sys.stdin); assert p["events"] == [] and type(p["next_cursor"]) is int; print("Scan cursor verified; no historical event data emitted.")'
unset TAIL_JSON NEXT_JSON
sudo systemctl start taptrack-cabinet.service
wait_active taptrack-cabinet.service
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
LOCAL_INDEX=$(mktemp)
chmod 0600 "$LOCAL_INDEX"
wait_http "$CABINET_ORIGIN/" --connect-to 192.168.1.45:5177:127.0.0.1:5177 \
  --noproxy '*' --user "$CABINET_USER"
curl --fail --silent --show-error --connect-timeout 2 --max-time 10 \
  --connect-to 192.168.1.45:5177:127.0.0.1:5177 --noproxy '*' --user "$CABINET_USER" \
  --output "$LOCAL_INDEX" "$CABINET_ORIGIN/"
cmp --silent "$LOCAL_INDEX" \
  "/home/taptrack/taptrack-releases/$RELEASE/cabinet/dist/index.html"
rm -f -- "$LOCAL_INDEX"
LOCAL_INDEX=''
trap - ERR INT TERM
```

The HTTPS check preserves the original `192.168.1.45` Host and TLS identity while curl's `--connect-to` maps the TCP connection locally to `127.0.0.1:5177`; `--noproxy '*'` prevents an inherited proxy from routing it elsewhere. Certificate verification remains enabled. `curl --user "$CABINET_USER"` prompts for the existing Basic Auth password; do not put it in shell history. In the authenticated Cabinet browser, confirm the index and every referenced JS/CSS request return successfully. Confirm certificate, origin, authentication, systemd user, and Nginx config/prefix are unchanged. Never request scans from cursor zero or print scan payloads; the tail and follow-up checks above assert emptiness while revealing no historical NFC identities. Do not actuate the cabinet.

Verify the active NFC process still has actuation false and the controller disarmed. Verify DB path/history and journal path/content remain present and unchanged by deployment.

## Reboot Check and Fail-Safe Recovery

Reboot verification is a separate approved maintenance action. Keep the motor power physically isolated and the actuation inhibit effective. If any verification fails, the trap below persistently masks and stops both TapTrack services before another reboot. Do not remove the masks unless the full gate has passed and separate approval is recorded. After SSH reconnects, run:

```bash
set -euo pipefail
RELEASE='<full-commit-sha-rc3>'
DB_PATH='<verified-active-sqlite-path>'
JOURNAL_PATH='<verified-active-motor-journal-path>'
fail_safe() {
  local exit_code=$?
  trap - ERR INT TERM
  sudo systemctl mask --now taptrack-cabinet.service taptrack-nfc.service || true
  if [[ "$exit_code" -eq 0 ]]; then exit_code=1; fi
  exit "$exit_code"
}
trap fail_safe ERR INT TERM
wait_active() {
  local unit="$1"
  for attempt in $(seq 1 30); do
    systemctl is-active --quiet "$unit" && return 0
    sleep 1
  done
  echo "Timed out waiting for $unit." >&2
  return 1
}
systemctl is-enabled taptrack-nfc.service taptrack-cabinet.service
wait_active taptrack-nfc.service
wait_active taptrack-cabinet.service
test "$(readlink -f /home/taptrack/tap-track-clean/pi_service/release-current)" = "/home/taptrack/taptrack-releases/$RELEASE/pi_service"
test "$(readlink -f /home/taptrack/tap-track-clean/cabinet/dist)" = "/home/taptrack/taptrack-releases/$RELEASE/cabinet/dist"
sudo -u taptrack /usr/sbin/nginx -t -p /home/taptrack/tap-track-clean/cabinet/ -c /home/taptrack/tap-track-clean/cabinet/deploy/nginx.conf
test -s /home/taptrack/tap-track-clean/cabinet/dist/index.html
test -f "$DB_PATH"
if [[ -f "$JOURNAL_PATH" ]]; then test -s "$JOURNAL_PATH"; fi
curl --fail --silent --show-error --connect-timeout 2 --max-time 5 http://127.0.0.1:5001/nfc/status | python3 -c 'import json,sys; m=json.load(sys.stdin)["motor"]; assert m["actuation_enabled"] is False and m["armed"] is False'
TAIL_JSON=$(curl --fail --silent --show-error --connect-timeout 2 --max-time 5 'http://127.0.0.1:5001/api/scans?tail=1')
CURSOR=$(printf '%s' "$TAIL_JSON" | python3 -c 'import json,sys; p=json.load(sys.stdin); assert p["events"] == [] and type(p["next_cursor"]) is int and p["has_more"] is False; print(p["next_cursor"])')
NEXT_JSON=$(curl --fail --silent --show-error --connect-timeout 2 --max-time 5 "http://127.0.0.1:5001/api/scans?after=$CURSOR&limit=50")
printf '%s' "$NEXT_JSON" | python3 -c 'import json,sys; p=json.load(sys.stdin); assert p["events"] == [] and type(p["next_cursor"]) is int; print("Scan cursor verified; no historical event data emitted.")'
unset TAIL_JSON NEXT_JSON
```

Then verify the original HTTPS/auth/certificate behavior in the Cabinet browser and confirm the DB event history and journal state against the protected pre-deployment record. Do not compare a live journal byte-for-byte if normal startup safely advances its status; verify its path and preserved state instead.

Never automatically roll back to NFC release `4bec237b162cb2d97304744a86aaa4bc00c770b7`. Before activation, identify and independently test a compatible paired fallback. A fallback is valid only if its NFC tail contract matches its Cabinet cursor implementation and the exact pair passes the same mocked and staging smoke tests. The preserved real `dist` snapshot is not a fallback by itself.

If activation/reboot verification fails and no independently verified compatible pair exists, keep the physical motor power disconnected, keep actuation inhibited, and run `sudo systemctl mask --now taptrack-cabinet.service taptrack-nfc.service`. The persistent masks survive reboot and prevent automatic service restart. Preserve DB/journal and candidate files, and leave the system unavailable for operator diagnosis. Do not unmask, switch to `4bec237...`, delete data, or alter Nginx/security settings. If a verified pair exists, it still requires separate approval; while the motor remains isolated, stop and mask both services, atomically switch both references, verify checksums, then unmask and start NFC followed by Cabinet. Never stop or signal the unrelated Nginx master.

## Permanent Repository-to-Pi Rule

Every release originates from one reviewed clean Git commit and produces one immutable paired artifact. Compare the complete commissioned source inventory with tracked repository source and classify every difference. Run the explicit mocked Pi suite, Linux AF_UNIX recovery tests, complete Cabinet suite, and production build. Record the commit, tool versions, manifest, and checksums. Missing files or unexplained differences block packaging. Deploy only the artifact that passed staging; never copy selected working-tree files manually, package from a dirty tree, overwrite a version directory, reuse a release ID, or infer live paths from templates. Preserve DB, journal, Nginx root, security configuration, and actuation inhibit independently of code releases.