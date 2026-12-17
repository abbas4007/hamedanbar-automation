from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
VIEWS = ROOT / "apps" / "secretariat" / "views.py"
CONFIDENTIALITY = ROOT / "apps" / "secretariat" / "confidentiality.py"
ONLINE_REQUEST_VIEWS = ROOT / "apps" / "secretariat" / "online_request_views.py"
SOURCE_COMMAND = Path(__file__).parent / "explain_delivery_inbox.py"
TARGET_DIR = ROOT / "apps" / "secretariat" / "management" / "commands"
TARGET = TARGET_DIR / "explain_delivery_inbox.py"


def atomic_write(path: Path, data: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise


def main() -> None:
    for path in (VIEWS, CONFIDENTIALITY, ONLINE_REQUEST_VIEWS, SOURCE_COMMAND):
        if not path.is_file():
            raise SystemExit(f"Required file missing: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")

    views_text = VIEWS.read_text(encoding="utf-8-sig")
    required_markers = (
        "def _delivery_querysets_for_user(",
        "def _build_unified_inbox_page(",
        ".union(",
        "all=True",
    )
    missing = [marker for marker in required_markers if marker not in views_text]
    if missing:
        raise SystemExit(
            "Current views.py does not appear to contain the Delivery UNION ALL patch. "
            f"Missing markers: {missing}. Nothing was installed."
        )
    if "def filter_visible_content_deliveries(" not in CONFIDENTIALITY.read_text(encoding="utf-8-sig"):
        raise SystemExit("Central confidentiality policy was not found. Nothing was installed.")
    if "def _visible_requests(" not in ONLINE_REQUEST_VIEWS.read_text(encoding="utf-8-sig"):
        raise SystemExit("Online-request visibility function was not found. Nothing was installed.")

    source = SOURCE_COMMAND.read_bytes()
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    for init in (TARGET_DIR.parent / "__init__.py", TARGET_DIR / "__init__.py"):
        if not init.exists():
            init.write_text("", encoding="utf-8")

    if TARGET.exists():
        current = TARGET.read_bytes()
        if hashlib.sha256(current).digest() == hashlib.sha256(source).digest():
            print("Explain command is already installed; no files changed.")
            print(f"Command: {TARGET.relative_to(ROOT)}")
            return
        backup_root = ROOT / ".explain-inbox-backups"
        backup_root.mkdir(exist_ok=True)
        backup_dir = backup_root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_dir.mkdir()
        shutil.copy2(TARGET, backup_dir / TARGET.name)
        print(f"Previous command backup: {(backup_dir / TARGET.name).relative_to(ROOT)}")

    atomic_write(TARGET, source)
    print("Installed real Inbox EXPLAIN ANALYZE management command.")
    print(f"Command: {TARGET.relative_to(ROOT)}")
    print(f"SHA256: {hashlib.sha256(source).hexdigest()}")
    print("Only a diagnostic management command was added; no views/models/migrations/data/indexes changed.")
    print("Next: python manage.py explain_delivery_inbox --user-id <STAFF_USER_ID>")


if __name__ == "__main__":
    main()
