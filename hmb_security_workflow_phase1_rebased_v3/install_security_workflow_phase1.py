from __future__ import annotations

"""Fail-closed installer for the rebased Hamedan Bar security/workflow phase 1.

The 22 existing source files are replaced only when their SHA-256 exactly
matches the source snapshot supplied by the user in this review cycle. This
preserves local customizations and prevents partial/ambiguous patching.
No database migration is executed by this script.
"""

import ast
import hashlib
import shutil
import sys
from datetime import datetime
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
BASELINE_DIR = PACKAGE_DIR / "source_snapshot"
UPDATED_DIR = PACKAGE_DIR / "files"

REQUIRED_MIGRATIONS = (
    "0026_onlinerequestrejectionsmsoutbox.py",
    "0027_notification_pwa.py",
    "0028_onlinerequestreturnedsmsoutbox.py",
)

ORG_SERVICES_RELATIVE = Path("apps/organizations/services.py")
TRANSFER_PRIMARY_OLD_SHA256 = "739a4230ef8e260fc32b9de7253b535bfdb1bb31b10cf37d814befbaa93d379b"
TRANSFER_PRIMARY_NEW_SHA256 = "38ca5c9942cafde319583913d42bbcd5aa58cf2b6464a00b30424b39bc648a36"
TRANSFER_PRIMARY_NEW = 'def transfer_primary_assignment(*, membership_id, unit_id, title="", effective_date=None):\n    # Match delivery routing and appointment administration: Unit -> Membership.\n    unit = _get_active_unit(unit_id)\n    membership = _get_active_membership(membership_id)\n\n    if membership.association_id != unit.association_id:\n        raise ValidationError("واحد مقصد متعلق به کانون این کارمند نیست.")\n\n    transfer_date = effective_date or timezone.localdate()\n    if transfer_date < membership.joined_at:\n        raise ValidationError("تاریخ انتقال نمی\u200cتواند قبل از شروع همکاری باشد.")\n\n    assignments = list(\n        UnitAssignment.objects.select_for_update()\n        .filter(membership=membership, is_active=True)\n        .order_by("pk")\n    )\n    target_assignment = next((item for item in assignments if item.unit_id == unit.pk), None)\n\n    if target_assignment and target_assignment.is_primary:\n        return target_assignment\n    if target_assignment and target_assignment.started_at > transfer_date:\n        raise ValidationError("تاریخ انتقال نمی\u200cتواند قبل از شروع انتساب مقصد باشد.")\n\n    previous_primary = [\n        item for item in assignments\n        if item.is_primary and item.unit_id != unit.pk\n    ]\n    for assignment in previous_primary:\n        if transfer_date < assignment.started_at:\n            raise ValidationError("تاریخ انتقال نمی\u200cتواند قبل از شروع انتساب فعلی باشد.")\n\n    for assignment in previous_primary:\n        assignment.is_active = False\n        assignment.ended_at = transfer_date\n        assignment.full_clean()\n        assignment.save(update_fields=("is_active", "ended_at"))\n\n    if target_assignment:\n        target_assignment.is_primary = True\n        if title:\n            target_assignment.title = title\n        target_assignment.full_clean()\n        target_assignment.save(update_fields=("is_primary", "title"))\n        return target_assignment\n\n    assignment = UnitAssignment(\n        membership=membership,\n        unit=unit,\n        title=title,\n        is_primary=True,\n        is_active=True,\n        started_at=transfer_date,\n    )\n    assignment.full_clean()\n    assignment.save()\n    return assignment\n'


def stage_guarded_organization_function(staged_existing: dict[Path, tuple[bytes, bytes]]) -> bool:
    """Patch one reviewed organization service function without replacing its whole module."""
    target = PROJECT_ROOT / ORG_SERVICES_RELATIVE
    if not target.is_file():
        fail(f"فایل لازم برای کنترل ترتیب قفل‌ها پیدا نشد: {ORG_SERVICES_RELATIVE}")
    original = target.read_bytes()
    try:
        has_bom = original.startswith(b"\xef\xbb\xbf")
        source = original.decode("utf-8-sig")
        tree = ast.parse(source, filename=str(ORG_SERVICES_RELATIVE))
    except (UnicodeDecodeError, SyntaxError) as exc:
        fail(f"فایل سرویس سازمانی قابل بررسی نیست: {exc}")

    matches = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "transfer_primary_assignment"
    ]
    if len(matches) != 1:
        fail("تابع transfer_primary_assignment در apps/organizations/services.py دقیقاً یک‌بار پیدا نشد؛ هیچ فایلی نوشته نشد.")

    node = matches[0]
    lines = source.splitlines(keepends=True)
    old_function = "".join(lines[node.lineno - 1:node.end_lineno])
    normalized_old = old_function.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    current_function_hash = hashlib.sha256(normalized_old).hexdigest()

    if current_function_hash == TRANSFER_PRIMARY_NEW_SHA256:
        return False
    if current_function_hash != TRANSFER_PRIMARY_OLD_SHA256:
        fail("Source drift در apps/organizations/services.py::transfer_primary_assignment؛ ترتیب قفل تابع با نسخهٔ بررسی‌شده فرق دارد و هیچ فایلی نوشته نشد.")

    crlf_count = source.count("\r\n")
    lf_count = source.count("\n")
    newline = "\r\n" if crlf_count and crlf_count >= lf_count / 2 else "\n"
    new_function = TRANSFER_PRIMARY_NEW.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)
    updated_lines = lines[:node.lineno - 1] + [new_function] + lines[node.end_lineno:]
    updated_source = "".join(updated_lines)
    payload = (b"\xef\xbb\xbf" if has_bom else b"") + updated_source.encode("utf-8")
    compile_candidate_python(ORG_SERVICES_RELATIVE, payload)
    staged_existing[ORG_SERVICES_RELATIVE] = (original, payload)
    return True


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalized_source(value: bytes, relative: Path) -> bytes:
    """Normalize UTF-8 BOM/newlines for idempotent comparison only."""
    try:
        text = value.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"UTF-8 decode failed for {relative}: {exc}")
    return text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")


def safe_relative_path(value: Path) -> Path:
    if value.is_absolute() or ".." in value.parts or not value.parts:
        fail(f"Unsafe package path: {value}")
    return value


def preserve_text_format(original: bytes, updated: bytes, relative: Path) -> bytes:
    """Keep the user's BOM and newline convention when replacing UTF-8 source."""
    try:
        has_bom = original.startswith(b"\xef\xbb\xbf")
        original_text = original.decode("utf-8-sig")
        updated_text = updated.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"UTF-8 decode failed for {relative}: {exc}")

    crlf_count = original_text.count("\r\n")
    lf_count = original_text.count("\n")
    newline = "\r\n" if crlf_count and crlf_count >= lf_count / 2 else "\n"
    normalized = updated_text.replace("\r\n", "\n").replace("\r", "\n")
    rendered = normalized.replace("\n", newline).encode("utf-8")
    return (b"\xef\xbb\xbf" if has_bom else b"") + rendered


def write_atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".hmb-phase1.tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def compile_candidate_python(relative: Path, payload: bytes) -> None:
    if relative.suffix != ".py":
        return
    try:
        source = payload.decode("utf-8-sig")
        compile(source, str(relative), "exec")
    except (UnicodeDecodeError, SyntaxError) as exc:
        fail(f"Candidate Python file is invalid ({relative}): {exc}")


def main() -> int:
    if not (PROJECT_ROOT / "manage.py").is_file():
        fail("نصاب را از پوشهٔ ریشهٔ پروژه، کنار manage.py اجرا کن.")
    if not BASELINE_DIR.is_dir() or not UPDATED_DIR.is_dir():
        fail("محتوای baseline یا files در بسته پیدا نشد.")

    migration_dir = PROJECT_ROOT / "apps" / "secretariat" / "migrations"
    missing = [name for name in REQUIRED_MIGRATIONS if not (migration_dir / name).is_file()]
    if missing:
        fail("مهاجرت‌های پایهٔ پیامک/PWA/عودت پیدا نشدند: " + ", ".join(missing))
    pwa_migration = migration_dir / "0027_notification_pwa.py"
    try:
        if "HMB_NOTIFICATION_PWA_V1" not in pwa_migration.read_text(encoding="utf-8-sig"):
            fail("مهاجرت 0027 متعلق به نسخهٔ PWA مورد انتظار نیست.")
    except UnicodeDecodeError as exc:
        fail(f"خواندن migration 0027 ناموفق بود: {exc}")

    baseline_files = sorted(p for p in BASELINE_DIR.rglob("*") if p.is_file())
    updated_files = sorted(p for p in UPDATED_DIR.rglob("*") if p.is_file())
    baseline_relatives = {p.relative_to(BASELINE_DIR) for p in baseline_files}
    updated_relatives = {p.relative_to(UPDATED_DIR) for p in updated_files}

    # Existing files: exact baseline hash -> update; exact updated hash -> idempotent.
    staged_existing: dict[Path, tuple[bytes, bytes]] = {}
    already_existing = 0
    for relative in sorted(baseline_relatives):
        relative = safe_relative_path(relative)
        baseline_path = BASELINE_DIR / relative
        updated_path = UPDATED_DIR / relative
        target = PROJECT_ROOT / relative
        if not updated_path.is_file():
            fail(f"نسخهٔ اصلاح‌شدهٔ فایل در بسته وجود ندارد: {relative}")
        if not target.is_file():
            fail(f"فایل موردنیاز پروژه پیدا نشد: {relative}")

        original = target.read_bytes()
        current_hash = sha256_bytes(original)
        baseline_hash = sha256_file(baseline_path)
        updated_raw = updated_path.read_bytes()
        updated_hash = sha256_bytes(updated_raw)

        if (
            current_hash == updated_hash
            or normalized_source(original, relative) == normalized_source(updated_raw, relative)
        ):
            already_existing += 1
            continue
        if current_hash != baseline_hash:
            fail(
                f"Source drift در {relative}: فایل با snapshot ارسالی یا نسخهٔ اصلاح‌شده یکسان نیست؛ هیچ فایلی نوشته نشد."
            )

        payload = preserve_text_format(original, updated_raw, relative)
        compile_candidate_python(relative, payload)
        staged_existing[relative] = (original, payload)

    guarded_org_function_updated = stage_guarded_organization_function(staged_existing)

    # New files: add only when absent, or accept an identical previous installation.
    new_relatives = updated_relatives - baseline_relatives
    staged_new: dict[Path, bytes] = {}
    already_new = 0
    for relative in sorted(new_relatives):
        relative = safe_relative_path(relative)
        source = UPDATED_DIR / relative
        destination = PROJECT_ROOT / relative
        payload = source.read_bytes()
        compile_candidate_python(relative, payload)
        if destination.exists():
            if not destination.is_file() or sha256_file(destination) != sha256_bytes(payload):
                fail(f"فایل جدید با محتوای متفاوت از قبل وجود دارد: {relative}")
            already_new += 1
            continue
        staged_new[relative] = payload

    # No unexpected baseline/output files are allowed in this package.
    if baseline_relatives - updated_relatives:
        fail("بسته ناقص است: یک یا چند فایل baseline نسخهٔ اصلاح‌شده ندارد.")

    if not staged_existing and not staged_new:
        print("Security/workflow phase 1 (rebased) is already installed.")
        print(f"Verified existing files: {len(baseline_relatives)}; new files: {len(new_relatives)}")
        return 0

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = PROJECT_ROOT / ".security-workflow-backups" / ("rebased-" + stamp)

    # Complete all backups before the first write.
    for relative, (original, _payload) in staged_existing.items():
        backup = backup_root / relative
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT_ROOT / relative, backup)

    written_existing: list[Path] = []
    written_new: list[Path] = []
    try:
        for relative, (_original, payload) in staged_existing.items():
            write_atomic(PROJECT_ROOT / relative, payload)
            written_existing.append(relative)
        for relative, payload in staged_new.items():
            write_atomic(PROJECT_ROOT / relative, payload)
            written_new.append(relative)
    except Exception as exc:
        for relative in reversed(written_new):
            (PROJECT_ROOT / relative).unlink(missing_ok=True)
        for relative in reversed(written_existing):
            backup = backup_root / relative
            if backup.is_file():
                shutil.copy2(backup, PROJECT_ROOT / relative)
        fail(f"نصب ناموفق بود؛ تلاش برای بازگردانی انجام شد: {type(exc).__name__}: {exc}")

    print("Security/workflow phase 1 (rebased) applied successfully.")
    print(f"Verified existing source files: {len(baseline_relatives)}")
    print(f"Updated snapshot files: {len(staged_existing) - int(guarded_org_function_updated)}")
    print(f"Guarded organization lock-order function updated: {guarded_org_function_updated}")
    print(f"Added new files: {len(staged_new)}")
    print(f"Already up to date: {already_existing + already_new + int(not guarded_org_function_updated)}")
    print(f"Backup: {backup_root if staged_existing else 'not needed'}")
    print("No database migration was executed.")
    print("Next: run the checks and tests listed in README_FA.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
