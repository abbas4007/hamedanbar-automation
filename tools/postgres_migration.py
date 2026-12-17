#!/usr/bin/env python
"""Conservative, two-stage SQLite -> PostgreSQL data migration for HMDBar.

Usage:
  python tools/postgres_migration.py prepare
  python tools/postgres_migration.py restore --snapshot-dir backups/... \
      --confirm-target-name hmdbareblagh_dev

The script never edits .env, never deletes SQLite/private files, refuses a
non-empty PostgreSQL target, and verifies model counts plus file hashes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_NAME = "migration_manifest.json"
FIXTURE_NAME = "sqlite_data.json"
SQLITE_BACKUP_NAME = "sqlite_source_backup.sqlite3"
RESTORE_REPORT_NAME = "postgres_restore_report.json"
EXCLUDED_MODEL_LABELS = {"sessions.session"}
REQUIRED_MIGRATIONS = {
    ("organizations", "0007_seed_organizational_structure"),
    ("secretariat", "0008_private_attachment_storage"),
}


def _configure_and_setup(backend: str) -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hmdbareblagh.settings")
    # The settings loader uses setdefault(), so this explicit process value
    # takes precedence over DB_ENGINE in the user's .env.
    os.environ["DB_ENGINE"] = backend
    sys.path.insert(0, str(PROJECT_ROOT))
    import django

    django.setup()


def _safe_snapshot_directory(value: str | None) -> Path:
    if value:
        target = Path(value).expanduser().resolve()
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        private_backup_root = PROJECT_ROOT.parent / f"{PROJECT_ROOT.name}-private-backups"
        target = (private_backup_root / f"postgres-migration-{stamp}").resolve()

    project_root = PROJECT_ROOT.resolve()
    if target == project_root or project_root in target.parents:
        raise RuntimeError(
            "snapshot شامل اطلاعات محرمانه است و نباید داخل پوشه پروژه/مخزن Git ذخیره شود؛ "
            "یک مسیر خارج از پروژه انتخاب کنید."
        )
    if target.exists():
        raise RuntimeError(f"مسیر خروجی از قبل وجود دارد؛ چیزی بازنویسی نشد: {target}")
    target.mkdir(parents=True, mode=0o700)
    return target


def _sqlite_online_backup(source_path: Path, destination_path: Path) -> str:
    if not source_path.is_file():
        raise RuntimeError(f"فایل دیتابیس SQLite پیدا نشد: {source_path}")

    source = sqlite3.connect(str(source_path), timeout=30)
    destination = sqlite3.connect(str(destination_path), timeout=30)
    try:
        integrity = source.execute("PRAGMA integrity_check").fetchone()
        integrity_result = integrity[0] if integrity else "no result"
        if integrity_result != "ok":
            raise RuntimeError(f"SQLite integrity_check موفق نبود: {integrity_result}")
        # SQLite's backup API includes committed data from WAL safely; a plain
        # file copy would not provide the same guarantee while WAL is active.
        source.backup(destination, pages=1000, sleep=0.1)
        destination_integrity = destination.execute("PRAGMA integrity_check").fetchone()
        destination_result = destination_integrity[0] if destination_integrity else "no result"
        if destination_result != "ok":
            raise RuntimeError(
                f"نسخه پشتیبان SQLite از نظر یکپارچگی معتبر نیست: {destination_result}"
            )
        destination.commit()
        return integrity_result
    finally:
        destination.close()
        source.close()


def _require_migration_state(connection) -> None:
    from django.db.migrations.executor import MigrationExecutor
    from django.db.migrations.recorder import MigrationRecorder

    recorder = MigrationRecorder(connection)
    applied = recorder.applied_migrations()
    missing = sorted(REQUIRED_MIGRATIONS - applied)
    if missing:
        names = ", ".join(f"{app}.{name}" for app, name in missing)
        raise RuntimeError(
            "پیش‌نیازهای مهاجرت دیتابیس روی SQLite اعمال نشده‌اند: "
            f"{names}. ابتدا وضعیت Migrationها را اصلاح کنید."
        )

    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    if plan:
        pending = ", ".join(
            f"{migration.app_label}.{migration.name}"
            for migration, _backwards in plan
        )
        raise RuntimeError(
            "SQLite هنوز Migration اعمال‌نشده دارد؛ ابتدا روی SQLite اجرا کنید: "
            f"{pending}"
        )


def _model_counts(apps, alias: str = "default") -> dict[str, int]:
    counts: dict[str, int] = {}
    for model in apps.get_models(include_auto_created=True):
        label = model._meta.label_lower
        if (
            label in EXCLUDED_MODEL_LABELS
            or model._meta.proxy
            or not model._meta.managed
        ):
            continue
        counts[label] = model._base_manager.using(alias).count()
    return dict(sorted(counts.items()))


def _sha256_storage_file(storage, name: str) -> str:
    digest = hashlib.sha256()
    with storage.open(name, "rb") as stored_file:
        for chunk in iter(lambda: stored_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_manifest(apps, alias: str = "default") -> list[dict[str, str]]:
    from django.db import models

    entries: list[dict[str, str]] = []
    for model in apps.get_models(include_auto_created=False):
        if model._meta.proxy or not model._meta.managed:
            continue
        for field in model._meta.concrete_fields:
            if not isinstance(field, models.FileField):
                continue
            queryset = model._base_manager.using(alias).exclude(**{field.name: ""})
            for pk, stored_name in queryset.values_list("pk", field.name).iterator():
                if not stored_name:
                    continue
                try:
                    digest = _sha256_storage_file(field.storage, str(stored_name))
                except Exception as exc:
                    raise RuntimeError(
                        "فایل ارجاع‌شده در SQLite پیدا نشد یا قابل خواندن نیست؛ "
                        f"مدل={model._meta.label}، فیلد={field.name}، شناسه={pk}، "
                        f"نام فایل={stored_name!s}، خطا={exc}"
                    ) from exc
                entries.append({
                    "model": model._meta.label_lower,
                    "field": field.name,
                    "pk": str(pk),
                    "name": str(stored_name),
                    "sha256": digest,
                })
    entries.sort(key=lambda item: (item["model"], item["field"], item["pk"]))
    return entries


def _verify_file_manifest(apps, entries: list[dict[str, str]]) -> None:
    for entry in entries:
        try:
            model = apps.get_model(entry["model"])
            field = model._meta.get_field(entry["field"])
            actual_digest = _sha256_storage_file(field.storage, entry["name"])
        except Exception as exc:
            raise RuntimeError(
                "فایل‌های پیوست/پروفایل در مسیر خصوصی مقصد در دسترس نیستند؛ "
                f"مدل={entry.get('model')}، شناسه={entry.get('pk')}، "
                f"نام فایل={entry.get('name')}، خطا={exc}"
            ) from exc
        if actual_digest != entry["sha256"]:
            raise RuntimeError(
                "هش فایل مقصد با نسخه مبدأ برابر نیست؛ انتقال متوقف شد: "
                f"{entry['model']}#{entry['pk']} / {entry['name']}"
            )


def _load_manifest(snapshot_dir: Path) -> dict[str, Any]:
    manifest_path = snapshot_dir / MANIFEST_NAME
    fixture_path = snapshot_dir / FIXTURE_NAME
    sqlite_path = snapshot_dir / SQLITE_BACKUP_NAME
    if not manifest_path.is_file() or not fixture_path.is_file() or not sqlite_path.is_file():
        raise RuntimeError(
            "پوشه snapshot کامل نیست؛ باید شامل manifest، fixture و نسخه SQLite باشد."
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format_version") != 1:
        raise RuntimeError("نسخه ساختار snapshot پشتیبانی نمی‌شود.")
    if not manifest.get("models"):
        raise RuntimeError("فهرست شمارش مدل‌ها در manifest خالی است.")
    return manifest


def _prepare(snapshot_arg: str | None) -> None:
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections
    from django.apps import apps

    connection = connections["default"]
    if connection.vendor != "sqlite":
        raise RuntimeError("مرحله prepare فقط باید از دیتابیس SQLite خروجی بگیرد.")
    source_path = Path(connection.settings_dict["NAME"]).expanduser().resolve()
    connections.close_all()

    snapshot_dir = _safe_snapshot_directory(snapshot_arg)
    sqlite_backup = snapshot_dir / SQLITE_BACKUP_NAME
    integrity = _sqlite_online_backup(source_path, sqlite_backup)

    # Run every ORM read and dumpdata from the immutable snapshot, not from the
    # live source file that might change while the fixture is being produced.
    connection.settings_dict["NAME"] = str(sqlite_backup)
    connection.close()
    connection.ensure_connection()

    _require_migration_state(connection)
    from django.db.migrations.recorder import MigrationRecorder
    applied = MigrationRecorder(connection).applied_migrations()
    if ("secretariat", "0008_private_attachment_storage") not in applied:
        raise RuntimeError(
            "Migration خصوصی‌سازی پیوست‌ها روی SQLite اعمال نشده است؛ "
            "انتقال دیتابیس بدون بررسی فایل‌ها امن نیست."
        )

    counts = _model_counts(apps)
    files = _file_manifest(apps)
    fixture_path = snapshot_dir / FIXTURE_NAME
    call_command(
        "dumpdata",
        all=True,
        natural_foreign=True,
        exclude=["sessions"],
        output=str(fixture_path),
        format="json",
        verbosity=0,
    )
    if not fixture_path.is_file() or fixture_path.stat().st_size == 0:
        raise RuntimeError("خروجی dumpdata ساخته نشد یا خالی است.")

    manifest = {
        "format_version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "source_backend": "sqlite",
        "source_database_file": source_path.name,
        "sqlite_integrity_check": integrity,
        "sessions_excluded": True,
        "primary_keys_preserved": True,
        "models": counts,
        "files": files,
    }
    (snapshot_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\nآماده‌سازی مبدأ با موفقیت انجام شد.")
    print(f"تعداد مدل/جدول‌های شمارش‌شده: {len(counts)}")
    print(f"تعداد فایل‌های ارجاع‌شده و هش‌شده: {len(files)}")
    print(f"حجم fixture: {fixture_path.stat().st_size:,} bytes")
    print(f"پوشه snapshot: {snapshot_dir}")
    print("SQLite اصلی و فایل‌های خصوصی حذف یا جابه‌جا نشده‌اند.")


def _assert_postgres_database_empty(connection) -> None:
    tables = connection.introspection.table_names()
    if tables:
        short_list = ", ".join(sorted(tables)[:12])
        raise RuntimeError(
            "دیتابیس PostgreSQL مقصد خالی نیست؛ برای جلوگیری از ادغام یا "
            "بازنویسی داده‌ها، عملیات متوقف شد. جداول موجود: " + short_list
        )


def _clear_migration_generated_auth_metadata(connection) -> tuple[int, int]:
    """Remove only post_migrate-generated rows before restoring their source PKs.

    On a freshly migrated database Django creates ContentType and Permission
    rows. The SQLite fixture contains the original rows and primary keys; those
    IDs must remain stable for GenericForeignKey/audit references. The target
    database was required to be empty before migrate(), so no user/group/log
    data can be lost by clearing these generated metadata rows here.
    """
    from django.contrib.auth.models import Group, Permission
    from django.contrib.contenttypes.models import ContentType

    alias = connection.alias
    if Group.objects.using(alias).exists():
        raise RuntimeError(
            "پس از Migration گروهی در مقصد ساخته شده است؛ برای جلوگیری از حذف "
            "داده، پاک‌سازی metadata انجام نشد."
        )

    # Permission has an FK to ContentType; delete it first. Other relations to
    # ContentType (e.g. admin log entries) must be empty on this fresh target.
    permission_count = Permission.objects.using(alias).count()
    content_type_count = ContentType.objects.using(alias).count()
    Permission.objects.using(alias).all().delete()
    ContentType.objects.using(alias).all().delete()

    if (
        Permission.objects.using(alias).exists()
        or ContentType.objects.using(alias).exists()
    ):
        raise RuntimeError(
            "پاک‌سازی ContentType/Permission تولیدشده توسط Migration کامل نشد."
        )
    return permission_count, content_type_count


def _restore(snapshot_arg: str, confirm_target_name: str) -> None:
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections
    from django.apps import apps

    snapshot_dir = Path(snapshot_arg).expanduser().resolve()
    manifest = _load_manifest(snapshot_dir)
    connection = connections["default"]
    if connection.vendor != "postgresql":
        raise RuntimeError("مرحله restore فقط باید با DB_ENGINE=postgresql اجرا شود.")

    target_name = str(connection.settings_dict["NAME"])
    if not confirm_target_name or confirm_target_name != target_name:
        raise RuntimeError(
            "برای محافظت در برابر اجرای اشتباه، --confirm-target-name باید دقیقاً "
            "با DB_NAME تنظیم‌شده در .env برابر باشد."
        )

    connection.ensure_connection()
    _assert_postgres_database_empty(connection)

    # Verify all attachment/profile-photo bytes are already available at the
    # configured storage roots BEFORE any PostgreSQL schema/data is changed.
    _verify_file_manifest(apps, manifest["files"])

    print(f"مقصد PostgreSQL: {target_name}")
    print("اجرای Migrationها روی دیتابیس خالی...")
    call_command("migrate", interactive=False, verbosity=1)
    _require_migration_state(connection)

    permission_count, content_type_count = (
        _clear_migration_generated_auth_metadata(connection)
    )
    print(
        "ردیف‌های metadata ساخته‌شده خودکار توسط Django پاک شدند تا "
        "نسخه SQLite با همان شناسه‌های اصلی بازیابی شود: "
        f"Permission={permission_count}, ContentType={content_type_count}"
    )

    print("بازیابی داده‌ها با حفظ شناسه‌های اصلی...")
    fixture_path = snapshot_dir / FIXTURE_NAME
    call_command("loaddata", str(fixture_path), verbosity=1)

    # Django resets sequences after loaddata. Confirm the full project schema
    # and exact source counts before calling the restore complete.
    call_command("check", database=["default"], verbosity=1)
    actual_counts = _model_counts(apps)
    expected_counts = manifest["models"]
    differences = {
        label: {"source": expected_counts.get(label, 0), "postgres": actual_counts.get(label, 0)}
        for label in sorted(set(expected_counts) | set(actual_counts))
        if expected_counts.get(label, 0) != actual_counts.get(label, 0)
    }
    if differences:
        raise RuntimeError(
            "شمار رکوردهای SQLite و PostgreSQL برابر نیست؛ "
            + json.dumps(differences, ensure_ascii=False)
        )

    _verify_file_manifest(apps, manifest["files"])
    _require_migration_state(connection)

    report = {
        "completed_at": datetime.now().isoformat(timespec="seconds"),
        "target_backend": "postgresql",
        "target_database": target_name,
        "model_counts_match": True,
        "file_hashes_match": True,
        "migration_generated_metadata_removed_before_fixture": {
            "permissions": permission_count,
            "content_types": content_type_count,
        },
        "models": actual_counts,
        "files_verified": len(manifest["files"]),
        "source_snapshot": str(snapshot_dir),
    }
    report_path = snapshot_dir / RESTORE_REPORT_NAME
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\nبازیابی PostgreSQL با موفقیت تأیید شد.")
    print(f"مدل/جدول‌های بررسی‌شده: {len(actual_counts)}")
    print(f"فایل‌های بررسی‌شده با SHA-256: {report['files_verified']}")
    print("شمار رکوردها با SQLite برابر است؛ فایل‌های SQLite و خصوصی دست‌نخورده‌اند.")
    print(f"گزارش: {report_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="مهاجرت امن SQLite به PostgreSQL")
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_parser = subparsers.add_parser(
        "prepare",
        help="ساخت نسخه پشتیبان، manifest و fixture از SQLite",
    )
    prepare_parser.add_argument(
        "--snapshot-dir",
        default=None,
        help="مسیر اختصاصی خروجی؛ پیش‌فرض backups/postgres-migration-TIMESTAMP",
    )

    restore_parser = subparsers.add_parser(
        "restore",
        help="اجرای Migration و بازیابی fixture روی PostgreSQL خالی",
    )
    restore_parser.add_argument("--snapshot-dir", required=True)
    restore_parser.add_argument("--confirm-target-name", required=True)

    args = parser.parse_args()
    backend = "sqlite" if args.command == "prepare" else "postgresql"
    _configure_and_setup(backend)

    try:
        if args.command == "prepare":
            _prepare(args.snapshot_dir)
        else:
            _restore(args.snapshot_dir, args.confirm_target_name)
    except Exception as exc:
        print(f"\nعملیات متوقف شد: {exc}", file=sys.stderr)
        print(
            "هیچ فایل SQLite یا مخزن خصوصی حذف نشده است. دیتابیس PostgreSQL "
            "ممکن است پس از مرحله restore دارای Migrationهای اعمال‌شده باشد؛ "
            "قبل از تلاش مجدد وضعیت آن را بررسی کنید.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
