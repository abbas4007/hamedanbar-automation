from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path.cwd()
PACKAGE_ROOT = Path(__file__).resolve().parent
PAYLOAD_ROOT = PACKAGE_ROOT / "payload"
MANIFEST_PATH = PACKAGE_ROOT / "manifest.json"


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}\nNo project files were written.")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    if not (ROOT / "manage.py").is_file():
        fail("Run this installer from the Django project root beside manage.py.")
    if not MANIFEST_PATH.is_file():
        fail("Package manifest is missing.")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    plan: list[tuple[Path, bytes, str]] = []
    already_patched: list[str] = []
    drift: list[str] = []

    # Validate every target before creating backups or changing any file.
    for relative, hashes in manifest.items():
        target = ROOT / Path(relative)
        payload = PAYLOAD_ROOT / Path(relative)
        if not target.is_file():
            drift.append(f"Missing target: {relative}")
            continue
        if not payload.is_file():
            drift.append(f"Missing package payload: {relative}")
            continue

        current = target.read_bytes()
        current_hash = sha256(current)
        if current_hash == hashes["after_sha256"]:
            already_patched.append(relative)
            continue
        if current_hash != hashes["before_sha256"]:
            drift.append(f"Source drift: {relative}")
            continue

        plan.append((target, payload.read_bytes(), relative))

    if drift:
        for item in drift:
            print(item)
        fail("One or more files differ from the reviewed source snapshot.")

    if not plan:
        print("All test-fix files are already installed. No changes needed.")
        return 0

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root = ROOT / ".patch_backups" / f"failed_test_fixes_{stamp}"
    backup_root.mkdir(parents=True, exist_ok=False)

    original_bytes: dict[Path, bytes] = {}
    try:
        for target, new_bytes, relative in plan:
            old_bytes = target.read_bytes()
            original_bytes[target] = old_bytes
            backup = backup_root / Path(relative)
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(old_bytes)

        for target, new_bytes, relative in plan:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
            )
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(new_bytes)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp_name, target)
            finally:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass
    except Exception:
        for target, old_bytes in original_bytes.items():
            try:
                target.write_bytes(old_bytes)
            except OSError as rollback_error:
                print(f"ROLLBACK WARNING: {target}: {rollback_error}")
        fail("Write failed; attempted rollback from in-memory originals.")

    print("Test fixes installed successfully.")
    print(f"Updated files: {len(plan)}")
    print(f"Already patched: {len(already_patched)}")
    print(f"Backup: {backup_root.relative_to(ROOT)}")
    print("No production service code, settings, database, or migrations were changed.")
    print("No migration was executed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
