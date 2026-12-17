from __future__ import annotations

from datetime import datetime
import ast
import hashlib
from pathlib import Path
import shutil

ROOT = Path.cwd()
EXPECTED = {
    "apps/secretariat/models.py": "4ebc0c1dd43e98eb6eafb052a5993f168e3de673f5c92f9cdbadc8e122076748",
    "apps/secretariat/online_request_models.py": "79f2e3d5b4afe176772523406e3639823668b0a27a402873527ebe544c892598",
}
MIGRATION_REL = Path("apps/secretariat/migrations/0031_refine_targeted_indexes.py")
PACKAGE_ROOT = Path(__file__).resolve().parent


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_source(path: Path) -> tuple[bytes, str, str, bool]:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return raw, normalized, newline, bom


def encode_source(text: str, newline: str, bom: bool) -> bytes:
    body = text.replace("\n", newline).encode("utf-8")
    return (b"\xef\xbb\xbf" if bom else b"") + body


def replace_once(source: str, old: str, new: str, label: str) -> str:
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"Expected exactly one {label}; found {count}")
    return source.replace(old, new, 1)


def prepare_models(source: str) -> str:
    old_delivery_indexes = '''            models.Index(fields = ("recipient_unit", "status", "sent_at"), name = "sec_delivery_unit_box_idx"),
            models.Index(fields = ("recipient_user", "status", "sent_at"), name = "sec_delivery_user_box_idx"),
            # Match the default inbox ordering when status is not constrained.
            models.Index(fields = ("recipient_unit", "-sent_at", "-id"), name = "sec_del_unit_sort_idx"),
            models.Index(fields = ("recipient_user", "-sent_at", "-id"), name = "sec_del_user_sort_idx"),'''
    new_delivery_indexes = '''            models.Index(fields = ("recipient_unit", "status", "sent_at"), name = "sec_delivery_unit_box_idx"),
            models.Index(fields = ("recipient_user", "status", "sent_at"), name = "sec_delivery_user_box_idx"),
            # Match the unit action-inbox ordering when status is not constrained.
            models.Index(fields = ("recipient_unit", "-sent_at", "-id"), name = "sec_del_unit_sort_idx"),'''
    source = replace_once(source, old_delivery_indexes, new_delivery_indexes, "Delivery index block")

    old_event_indexes = '''        indexes = [
            models.Index(fields = ("delivery", "occurred_at", "id"), name = "sec_event_del_time_idx"),
        ]
'''
    source = replace_once(source, old_event_indexes, "", "DeliveryEvent composite index block")
    ast.parse(source)
    return source


def prepare_online_request_models(source: str) -> str:
    old = '''            # Supports latest event by request + event type in queue age calculations.
            models.Index(fields = ("online_request", "event_type", "-occurred_at", "-id"), name = "onreq_event_latest_idx"),'''
    new = '''            # Supports assignment-pending checks by request and event type.
            models.Index(fields = ("online_request", "event_type"), name = "onreq_evt_req_type_idx"),'''
    source = replace_once(source, old, new, "OnlineRequestEvent index definition")
    ast.parse(source)
    return source


def main() -> int:
    if not (ROOT / "manage.py").is_file():
        print("ERROR: نصاب را از ریشه پروژه، کنار manage.py اجرا کن.")
        return 2

    migration_source = PACKAGE_ROOT / "files" / MIGRATION_REL
    if not migration_source.is_file():
        print("ERROR: فایل Migration داخل بسته پیدا نشد؛ هیچ فایلی تغییر نکرد.")
        return 2

    targets = {rel: ROOT / Path(rel) for rel in EXPECTED}
    for rel, target in targets.items():
        if not target.is_file():
            print(f"ERROR: فایل لازم پیدا نشد: {rel}; هیچ فایلی تغییر نکرد.")
            return 2

    migration_target = ROOT / MIGRATION_REL
    if migration_target.exists():
        print("ERROR: Migration 0031 از قبل وجود دارد؛ از بازنویسی آن خودداری شد.")
        return 2

    raw_sources = {}
    normalized = {}
    metadata = {}
    for rel, target in targets.items():
        raw, text, newline, bom = read_source(target)
        current_hash = digest(raw)
        if current_hash != EXPECTED[rel]:
            print(f"ERROR: Source drift in {rel}; current SHA256={current_hash}; expected={EXPECTED[rel]}. No files written.")
            return 2
        raw_sources[rel] = raw
        normalized[rel] = text
        metadata[rel] = (newline, bom)

    try:
        updated = {
            "apps/secretariat/models.py": prepare_models(normalized["apps/secretariat/models.py"]),
            "apps/secretariat/online_request_models.py": prepare_online_request_models(normalized["apps/secretariat/online_request_models.py"]),
        }
        new_bytes = {rel: encode_source(text, *metadata[rel]) for rel, text in updated.items()}
        ast.parse(migration_source.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        print(f"ERROR: Preflight failed: {exc}. No files written.")
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = ROOT / ".index-refinement-backups" / stamp
    written = []
    try:
        backup_root.mkdir(parents=True, exist_ok=False)
        for rel, target in targets.items():
            backup_path = backup_root / Path(rel)
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup_path)
        migration_backup = backup_root / MIGRATION_REL
        migration_backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(migration_source, migration_backup)

        for rel, target in targets.items():
            target.write_bytes(new_bytes[rel])
            written.append((rel, target))
        migration_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(migration_source, migration_target)
        written.append((MIGRATION_REL.as_posix(), migration_target))
    except Exception as exc:
        for rel, target in reversed(written):
            if rel == MIGRATION_REL.as_posix():
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(raw_sources[rel])
        print(f"ERROR: Installation failed and rollback was attempted: {exc}")
        print(f"Backup directory: {backup_root}")
        return 2

    print("Index refinement installed successfully.")
    print("Backup:", backup_root.relative_to(ROOT))
    print("Updated: apps/secretariat/models.py")
    print("Updated: apps/secretariat/online_request_models.py")
    print("Added: apps/secretariat/migrations/0031_refine_targeted_indexes.py")
    print("No database migration was run. Existing indexes remain until migrate is executed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
