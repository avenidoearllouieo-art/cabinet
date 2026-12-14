#!/usr/bin/env python3
"""Build and validate immutable paired Cabinet/NFC release candidates."""

from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile


PI_RELEASE_FILES = (
    "nfc_service.py",
    "motor_controller.py",
    "motor_identity.py",
    "motor_recovery.py",
    "password_reset_service.py",
    "reader_adapters.py",
    "workflow_timing.py",
    "reconcile_motor_identity.py",
    "requirements.txt",
    "run_identity_tests.py",
    "test_motor_controller.py",
    "test_motor_recovery.py",
    "test_nfc_service.py",
    "test_password_reset_service.py",
    "test_motor_identity.py",
    "test_motor_connection.py",
    "test_service_entrypoint.py",
)
TEST_MODULES = (
    "test_motor_controller",
    "test_motor_recovery",
    "test_nfc_service",
    "test_password_reset_service",
    "test_motor_identity",
    "test_motor_connection",
    "test_service_entrypoint",
)
SKIPPED_DIRS = {".git", ".venv", "venv", "node_modules", "release-output"}
SAFE_ENVIRONMENT_NAMES = {
    "APPDATA",
    "COMSPEC",
    "HOMEDRIVE",
    "HOMEPATH",
    "LANG",
    "LC_ALL",
    "LOCALAPPDATA",
    "PATH",
    "PATHEXT",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "WINDIR",
}
MODULE_DISTRIBUTIONS = {"serial": "pyserial"}
SECRET_NAME_PATTERN = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|ACCESS[_-]?KEY|"
    r"CREDENTIAL|PRIVATE[_-]?KEY|AUTH|PROXY|VITE_|DEVICE_API_KEY|TAPTRACK_",
    re.IGNORECASE,
)
FORBIDDEN_PARTS = {
    ".git",
    "__pycache__",
    "firmware",
    "media",
    "node_modules",
    ".venv",
    "venv",
}


def fail(message: str) -> None:
    raise RuntimeError(message)


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def run(command: list[str], cwd: Path, environment: dict[str, str]) -> str:
    invocation = command
    if os.name == "nt" and command[0].lower() == "npm":
        npm_shim = shutil.which("npm.cmd")
        node_executable = shutil.which("node.exe") or shutil.which("node")
        npm_cli = Path(npm_shim).parent / "node_modules" / "npm" / "bin" / "npm-cli.js" if npm_shim else None
        if not npm_cli or not npm_cli.is_file() or not node_executable:
            fail("Could not locate node.exe and npm-cli.js beside npm.cmd.")
        invocation = [node_executable, str(npm_cli), *command[1:]]
    print(f"$ {' '.join(command)}", flush=True)
    completed = subprocess.run(
        invocation,
        cwd=cwd,
        env=environment,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if completed.stdout:
        print(completed.stdout, end="", flush=True)
    if completed.returncode:
        raise subprocess.CalledProcessError(completed.returncode, command)
    return completed.stdout.strip()


def clean_environment(home: Path) -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in SAFE_ENVIRONMENT_NAMES and not SECRET_NAME_PATTERN.search(name)
    }
    environment.update(
        {
            "HOME": str(home),
            "TMPDIR": str(home),
            "TEMP": str(home),
            "TMP": str(home),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return environment


@contextmanager
def quarantine_env_files(source: Path, scratch: Path):
    quarantine = scratch / "environment-files"
    moved: list[tuple[Path, Path]] = []
    for current, directories, filenames in os.walk(source):
        directories[:] = [name for name in directories if name not in SKIPPED_DIRS]
        for filename in filenames:
            if filename == ".npmrc":
                original = Path(current, filename)
            elif filename.startswith(".env") and filename != ".env.example":
                original = Path(current, filename)
            else:
                continue
            backup = quarantine / original.relative_to(source)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(original), str(backup))
            moved.append((original, backup))
    if moved:
        print(
            "Temporarily quarantined environment-file paths (contents not read): "
            + ", ".join(str(path.relative_to(source)) for path, _ in moved),
            flush=True,
        )
    try:
        yield
    finally:
        for original, backup in reversed(moved):
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(backup), str(original))
        if quarantine.exists():
            shutil.rmtree(quarantine)


def parse_runner_modules(pi_directory: Path) -> set[str]:
    runner = ast.parse(
        (pi_directory / "run_identity_tests.py").read_text(encoding="utf-8")
    )
    found: set[str] = set()
    for node in ast.walk(runner):
        if not isinstance(node, ast.Call):
            continue
        function_name = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if function_name != "loadTestsFromNames" or not node.args:
            continue
        values = node.args[0]
        if not isinstance(values, (ast.List, ast.Tuple)):
            fail("The mocked Pi runner must use a literal module list.")
        for value in values.elts:
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                fail("The mocked Pi runner contains a non-literal test module.")
            found.add(value.value.split(".", 1)[0])
    if found != set(TEST_MODULES):
        fail(f"Unexpected mocked test-module list: {sorted(found)}")
    return found


def local_imports_from(files: list[Path], local_modules: set[str]) -> set[str]:
    imports: set[str] = set()
    for path in files:
        if path.suffix != ".py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(
                    alias.name.split(".", 1)[0]
                    for alias in node.names
                    if alias.name.split(".", 1)[0] in local_modules
                )
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    fail(f"Relative imports are not supported in Pi release modules: {path}")
                if node.module and node.module.split(".", 1)[0] in local_modules:
                    imports.add(node.module.split(".", 1)[0])
            elif isinstance(node, ast.Call):
                function_name = node.func.id if isinstance(node.func, ast.Name) else ""
                if function_name not in {"__import__", "import_module"} or not node.args:
                    continue
                module_name = node.args[0]
                if isinstance(module_name, ast.Constant) and isinstance(module_name.value, str):
                    top_level = module_name.value.split(".", 1)[0]
                    if top_level in local_modules:
                        imports.add(top_level)
    return imports


def check_pi_dependency_closure(pi_directory: Path) -> dict[str, list[str]]:
    paths = [pi_directory / name for name in PI_RELEASE_FILES]
    missing_files = [path.name for path in paths if not path.is_file()]
    if missing_files:
        fail(f"Missing allowlisted Pi release files: {missing_files}")

    runner_modules = parse_runner_modules(pi_directory)
    allowlisted_modules = {Path(name).stem for name in PI_RELEASE_FILES if name.endswith(".py")}
    if not runner_modules.issubset(allowlisted_modules):
        fail("The release allowlist omits a mocked test module.")

    available_modules = {path.stem for path in pi_directory.glob("*.py")}
    local_modules = local_imports_from(paths, available_modules)
    missing_modules = local_modules - allowlisted_modules
    if missing_modules:
        fail(f"The Pi allowlist omits imported local modules: {sorted(missing_modules)}")

    requirements = set()
    for line in (pi_directory / "requirements.txt").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"([A-Za-z0-9_.-]+)", stripped)
        if not match:
            fail(f"Unsupported Pi requirement declaration: {stripped}")
        requirements.add(re.sub(r"[-_.]+", "-", match.group(1)).lower())

    external_modules: set[str] = set()
    stdlib = sys.stdlib_module_names
    for path in paths:
        if path.suffix != ".py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".", 1)[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split(".", 1)[0]]
            else:
                continue
            external_modules.update(
                name for name in names if name not in stdlib and name not in available_modules
            )
    missing_requirements = {
        re.sub(r"[-_.]+", "-", MODULE_DISTRIBUTIONS.get(name, name)).lower()
        for name in external_modules
    } - requirements
    if missing_requirements:
        fail(f"External Pi imports missing from requirements.txt: {sorted(missing_requirements)}")

    return {
        "local_modules": sorted(local_modules),
        "external_modules": sorted(external_modules),
        "requirements": sorted(requirements),
    }


def check_clean_source(source: Path) -> str:
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=source, text=True
    ).strip()
    status = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=source,
        text=True,
    )
    if status.strip():
        fail("Source checkout must be clean before packaging.")
    return commit


def parse_requirements_hash(source: Path) -> str:
    return digest(source / "pi_service" / "requirements.txt")


def payload_inventory(payload: Path) -> list[dict[str, str]]:
    inventory = []
    for path in sorted(item for item in payload.rglob("*") if item.is_file()):
        if path.is_symlink():
            fail(f"Symbolic links are not allowed in a release payload: {path}")
        relative = path.relative_to(payload).as_posix()
        inventory.append({"path": relative, "sha256": digest(path)})
    return inventory


def write_manifest(payload: Path, manifest: dict) -> None:
    (payload / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = []
    for path in sorted(item for item in payload.rglob("*") if item.is_file()):
        if path.name == "SHA256SUMS":
            continue
        lines.append(f"{digest(path)}  {path.relative_to(payload).as_posix()}")
    (payload / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")


def reject_forbidden_files(root: Path) -> None:
    for path in (item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root)
        lowered_parts = {part.lower() for part in relative.parts}
        if lowered_parts & FORBIDDEN_PARTS:
            fail(f"Forbidden release path: {relative.as_posix()}")
        name = path.name.lower()
        if (
            name == ".npmrc"
            or name.startswith(".env")
            or name.endswith((".sqlite", ".sqlite3", ".db", ".pyc", ".backup"))
            or "journal" in name
            or ".before-" in name
        ):
            fail(f"Forbidden release file: {relative.as_posix()}")


def safe_relative_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in value
        or (path.parts and ":" in path.parts[0])
    ):
        fail(f"Unsafe release path: {value}")
    return path


def validate_tree(root: Path, python: str, run_tests: bool) -> dict:
    reject_forbidden_files(root)
    manifest_path = root / "manifest.json"
    checksum_path = root / "SHA256SUMS"
    if not manifest_path.is_file() or not checksum_path.is_file():
        fail("Release is missing manifest.json or SHA256SUMS.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("activation_status") != "UNAPPROVED_PENDING_LINUX_TESTS":
        fail("RC activation status must remain unapproved pending Linux tests.")
    if manifest.get("linux_staging_tests", {}).get("status") != "NOT_RUN":
        fail("Linux staging tests must not be reported as passed by this build tool.")
    if not (root / "cabinet" / "dist" / "index.html").is_file():
        fail("Cabinet production index is missing from the release.")
    if not (root / "cabinet" / "deploy" / "nginx-workflow-ingress.conf").is_file():
        fail("Verified Cabinet workflow Nginx include is missing from the release.")

    expected_inventory = {
        safe_relative_path(entry["path"]).as_posix(): entry["sha256"]
        for entry in manifest.get("files", [])
    }
    if len(expected_inventory) != len(manifest.get("files", [])):
        fail("Manifest contains duplicate file paths.")
    actual_inventory = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name not in {"manifest.json", "SHA256SUMS"}
    }
    if actual_inventory != set(expected_inventory):
        fail(
            "Manifest inventory differs from archive payload: "
            f"missing={sorted(set(expected_inventory) - actual_inventory)}, "
            f"extra={sorted(actual_inventory - set(expected_inventory))}"
        )
    for relative, expected_hash in expected_inventory.items():
        if digest(root / PurePosixPath(relative)) != expected_hash:
            fail(f"Manifest hash mismatch: {relative}")

    checksum_entries = {}
    for line in checksum_path.read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            fail("Malformed SHA256SUMS entry.")
        relative = safe_relative_path(match.group(2)).as_posix()
        if relative in checksum_entries:
            fail(f"Duplicate SHA256SUMS entry: {relative}")
        checksum_entries[relative] = match.group(1)
    all_files = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name != "SHA256SUMS"
    }
    if set(checksum_entries) != all_files:
        fail("SHA256SUMS does not cover every release file exactly once.")
    for relative, expected_hash in checksum_entries.items():
        if digest(root / PurePosixPath(relative)) != expected_hash:
            fail(f"SHA256SUMS mismatch: {relative}")

    pi_directory = root / "pi_service"
    actual_pi_files = {path.name for path in pi_directory.iterdir() if path.is_file()}
    if actual_pi_files != set(PI_RELEASE_FILES):
        fail(
            "Pi release file set differs from allowlist: "
            f"missing={sorted(set(PI_RELEASE_FILES) - actual_pi_files)}, "
            f"extra={sorted(actual_pi_files - set(PI_RELEASE_FILES))}"
        )
    dependency_audit = check_pi_dependency_closure(pi_directory)

    if run_tests:
        with tempfile.TemporaryDirectory(prefix="taptrack-extracted-tests-") as temporary:
            temp_root = Path(temporary)
            environment = clean_environment(temp_root)
            environment.update(
                {
                    "PYTHONPATH": str(pi_directory),
                    "TAPTRACK_NFC_DB_PATH": str(temp_root / "nfc-events.sqlite3"),
                }
            )
            run(
                [
                    python,
                    "-B",
                    "-m",
                    "unittest",
                    "-v",
                    "test_motor_recovery.MotorRecoverySocketTests",
                ],
                pi_directory,
                environment,
            )
            run([python, "-B", "run_identity_tests.py"], pi_directory, environment)

    return {"files": len(actual_inventory), "dependency_audit": dependency_audit}


def safe_extract(archive: Path, destination: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        seen: set[str] = set()
        for member in tar.getmembers():
            path = safe_relative_path(member.name.removeprefix("./"))
            normalized = path.as_posix()
            if normalized == "." and member.isdir():
                continue
            if not normalized or normalized == "." or normalized in seen:
                fail(f"Duplicate or empty archive member: {member.name}")
            seen.add(normalized)
            if not (member.isfile() or member.isdir()):
                fail(f"Unsupported archive member type: {member.name}")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                fail(f"Could not read archive member: {member.name}")
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output)


def validate_archive(archive: Path, python: str, run_tests: bool) -> dict:
    sidecar = Path(f"{archive}.sha256")
    if sidecar.exists():
        expected_line = f"{digest(archive)}  {archive.name}"
        if sidecar.read_text(encoding="ascii").strip() != expected_line:
            fail("Archive SHA-256 sidecar mismatch.")
    with tempfile.TemporaryDirectory(prefix="taptrack-rc-validate-") as temporary:
        extracted = Path(temporary)
        safe_extract(archive, extracted)
        return validate_tree(extracted, python, run_tests)


def package_files(pi_directory: Path, payload: Path) -> None:
    check_pi_dependency_closure(pi_directory)
    target = payload / "pi_service"
    target.mkdir(parents=True)
    for relative in PI_RELEASE_FILES:
        shutil.copy2(pi_directory / relative, target / relative)


def build_candidate(source: Path, output_directory: Path, python: str, suffix: str) -> Path:
    source = source.resolve()
    output_directory = output_directory.resolve()
    if output_directory == source or source in output_directory.parents:
        fail("Output directory must be outside the clean source checkout.")
    commit = check_clean_source(source)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}", suffix):
        fail("Release suffix must be a short filesystem-safe identifier.")
    release_id = f"{commit}-{suffix}"
    archive = output_directory / f"taptrack-paired-{release_id}.tar.gz"
    sidecar = Path(f"{archive}.sha256")
    if archive.exists() or sidecar.exists():
        fail(f"Refusing to overwrite an existing release: {archive.name}")

    output_directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"taptrack-{suffix}-") as temporary:
        scratch = Path(temporary)
        payload = scratch / "payload"
        payload.mkdir()
        environment = clean_environment(scratch)
        npm_user_config = scratch / "npm-user.npmrc"
        npm_global_config = scratch / "npm-global.npmrc"
        npm_user_config.write_text("", encoding="ascii")
        npm_global_config.write_text("", encoding="ascii")
        python_executable = str(Path(python).resolve())

        with quarantine_env_files(source, scratch):
            cabinet_directory = source / "cabinet"
            pi_directory = source / "pi_service"
            dependency_audit = check_pi_dependency_closure(pi_directory)
            environment.update(
                {
                    "NPM_CONFIG_USERCONFIG": str(npm_user_config),
                    "NPM_CONFIG_GLOBALCONFIG": str(npm_global_config),
                    "VITE_DJANGO_API_BASE_URL": "/api",
                    "VITE_NFC_BRIDGE_URL": "/nfc-bridge/api/scans",
                    "VITE_DJANGO_SERVER_URL": "http://127.0.0.1:8000",
                }
            )
            run(
                [
                    "npm",
                    "ci",
                    "--no-audit",
                    "--no-fund",
                    "--userconfig",
                    str(npm_user_config),
                    "--globalconfig",
                    str(npm_global_config),
                    "--registry",
                    "https://registry.npmjs.org/",
                ],
                cabinet_directory,
                environment,
            )
            run(["npm", "test"], cabinet_directory, environment)

            with tempfile.TemporaryDirectory(prefix="taptrack-source-tests-") as test_temp:
                pi_environment = clean_environment(Path(test_temp))
                pi_environment.update(
                    {
                        "PYTHONPATH": str(pi_directory),
                        "TAPTRACK_NFC_DB_PATH": str(Path(test_temp) / "nfc-events.sqlite3"),
                    }
                )
                run([python_executable, "-B", "run_identity_tests.py"], pi_directory, pi_environment)

            cabinet_environment = clean_environment(scratch)
            cabinet_environment.update(
                {
                    "VITE_DJANGO_API_BASE_URL": "/api",
                    "VITE_NFC_BRIDGE_URL": "/nfc-bridge/api/scans",
                }
            )
            dist = payload / "cabinet" / "dist"
            run(
                [
                    "npm",
                    "run",
                    "build",
                    "--",
                    "--outDir",
                    str(dist),
                    "--emptyOutDir",
                ],
                cabinet_directory,
                cabinet_environment,
            )
            nginx_route = payload / "cabinet" / "deploy" / "nginx-workflow-ingress.conf"
            nginx_route.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cabinet_directory / "deploy" / "nginx-workflow-ingress.conf", nginx_route)
            node_version = run(["node", "--version"], cabinet_directory, cabinet_environment)
            npm_version = run(["npm", "--version"], cabinet_directory, cabinet_environment)
            vite_version = run(
                ["node", "-p", "require('./node_modules/vite/package.json').version"],
                cabinet_directory,
                cabinet_environment,
            )
            bundle_files = list((dist / "assets").glob("*.js"))
            if not bundle_files:
                fail("Cabinet build did not produce JavaScript assets.")
            for bundle in bundle_files:
                contents = bundle.read_text(encoding="utf-8")
                for pattern in (
                    r"X-API-Key",
                    r"BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY",
                    r"https?://[^\"' ]+:[^\"' ]+@",
                ):
                    if re.search(pattern, contents):
                        fail(f"Credential-like content found in built asset: {pattern}")

            package_files(pi_directory, payload)
            manifest = {
                "schema_version": 1,
                "release_id": release_id,
                "source_commit": commit,
                "activation_status": "UNAPPROVED_PENDING_LINUX_TESTS",
                "linux_staging_tests": {"status": "NOT_RUN"},
                "source_tests": {
                    "cabinet": "PASS",
                    "mocked_pi": "PASS",
                },
                "import_audit": {"status": "PASS", **dependency_audit},
                "built_utc": datetime.now(timezone.utc).isoformat(),
                "node": node_version,
                "npm": npm_version,
                "vite": vite_version,
                "python": run([python_executable, "--version"], source, clean_environment(scratch)),
                "build_command": "npm ci; npm test; npm run build -- --outDir <payload>/cabinet/dist",
                "cabinet_package_lock_sha256": digest(cabinet_directory / "package-lock.json"),
                "pi_requirements_sha256": parse_requirements_hash(source),
                "environment_policy": "credential-like environment variables removed; source .env* files quarantined and restored; no env values packaged",
                "files": payload_inventory(payload),
            }
            write_manifest(payload, manifest)
            reject_forbidden_files(payload)

            temporary_archive = scratch / archive.name
            with tarfile.open(temporary_archive, "w:gz", format=tarfile.PAX_FORMAT) as tar:
                for path in sorted(item for item in payload.rglob("*") if item.is_file()):
                    tar.add(path, arcname=path.relative_to(payload).as_posix(), recursive=False)

            validation = validate_archive(temporary_archive, python_executable, run_tests=True)
            print(
                "Extracted artifact tests passed: "
                f"{validation['files']} manifest files; import closure verified.",
                flush=True,
            )
            archive_hash = digest(temporary_archive)
            temporary_sidecar = scratch / f"{archive.name}.sha256"
            temporary_sidecar.write_text(
                f"{archive_hash}  {archive.name}\n", encoding="ascii"
            )

        if check_clean_source(source) != commit:
            fail("Source checkout changed during packaging.")
        shutil.move(str(temporary_archive), str(archive))
        shutil.move(str(temporary_sidecar), str(sidecar))
        print(f"RELEASE_ID={release_id}")
        print(f"SOURCE_COMMIT={commit}")
        print(f"ARCHIVE={archive}")
        print(f"ARCHIVE_SHA256={archive_hash}")
        print(f"MANIFEST_FILES={len(manifest['files'])}")
        return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="test, build, package, and validate a candidate")
    build.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    build.add_argument("--output-directory", required=True, type=Path)
    build.add_argument("--python", default=sys.executable)
    build.add_argument("--suffix", default="rc3")

    validate = commands.add_parser("validate", help="verify and test an extracted release archive")
    validate.add_argument("--archive", required=True, type=Path)
    validate.add_argument("--python", default=sys.executable)

    args = parser.parse_args()
    try:
        if args.command == "build":
            build_candidate(args.source, args.output_directory, args.python, args.suffix)
        else:
            result = validate_archive(args.archive.resolve(), str(Path(args.python).resolve()), True)
            print(f"VALIDATED_FILES={result['files']}")
            print("EXTRACTED_ARTIFACT_TESTS=PASS")
    except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())