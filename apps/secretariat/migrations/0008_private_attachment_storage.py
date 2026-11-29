"""Copy existing attachments to private storage and secure letter uploads."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import migrations, models

from apps.secretariat.models import letter_attachment_upload_to
from apps.secretariat.private_storage import PrivateOnlineRequestStorage


def _storage_sha256(storage, name):
    digest = hashlib.sha256()
    with storage.open(name, "rb") as stored_file:
        for chunk in iter(lambda: stored_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_rows(*, queryset, source_storage, destination_storage, label, issues):
    rows = queryset.exclude(file="").values_list("pk", "file", "sha256").iterator()
    for pk, file_name, expected_digest in rows:
        try:
            source_exists = source_storage.exists(file_name)
            destination_exists = destination_storage.exists(file_name)
            if destination_exists:
                destination_digest = _storage_sha256(destination_storage, file_name)
                if expected_digest and destination_digest == expected_digest:
                    continue
                if source_exists:
                    source_digest = _storage_sha256(source_storage, file_name)
                    if destination_digest == source_digest:
                        continue
                issues.append((label, pk, file_name, "مقصد موجود است اما هش آن با فایل مبدأ/رکورد تطابق ندارد"))
                continue

            if not source_exists:
                issues.append((label, pk, file_name, "فایل در مخزن مبدأ پیدا نشد"))
                continue

            source_digest = _storage_sha256(source_storage, file_name)
            if expected_digest and source_digest != expected_digest:
                issues.append((label, pk, file_name, "هش فایل مبدأ با مقدار ثبت‌شده در پایگاه داده تطابق ندارد"))
                continue

            with source_storage.open(file_name, "rb") as source_file:
                saved_name = destination_storage.save(file_name, source_file)
            if saved_name != file_name:
                destination_storage.delete(saved_name)
                issues.append((label, pk, file_name, "مخزن مقصد نام فایل را تغییر داد"))
                continue

            if _storage_sha256(destination_storage, file_name) != source_digest:
                issues.append((label, pk, file_name, "هش فایل کپی‌شده با فایل مبدأ یکسان نیست"))
        except (OSError, ValueError) as exc:
            issues.append((label, pk, file_name, str(exc)))


def copy_existing_attachments_to_private_storage(apps, schema_editor):
    database = schema_editor.connection.alias
    LetterAttachment = apps.get_model("secretariat", "LetterAttachment")
    OnlineRequestAttachment = apps.get_model("secretariat", "OnlineRequestAttachment")

    # `apps` here is Django's historical StateApps registry, not the Python
    # package named `apps`. Import the storage class at module scope instead.
    destination = PrivateOnlineRequestStorage()
    issues = []

    # Historical FileSystemStorage used MEDIA_ROOT; when unset, Django resolves
    # the relative default against the process working directory. In this
    # project that is expected to be BASE_DIR during manage.py/deployment runs.
    legacy_media_root = Path(getattr(settings, "MEDIA_ROOT", None) or settings.BASE_DIR)
    if not legacy_media_root.is_absolute():
        legacy_media_root = Path(settings.BASE_DIR) / legacy_media_root
    legacy_letter_storage = FileSystemStorage(
        location=str(legacy_media_root),
        base_url=None,
    )
    _copy_rows(
        queryset=LetterAttachment.objects.using(database),
        source_storage=legacy_letter_storage,
        destination_storage=destination,
        label="letter",
        issues=issues,
    )

    # Online-request attachments used BASE_DIR/private_media before the new
    # PRIVATE_MEDIA_ROOT default was moved outside the project directory.
    legacy_online_root = Path(
        getattr(settings, "PRIVATE_MEDIA_LEGACY_ROOT", None)
        or os.environ.get("PRIVATE_MEDIA_LEGACY_ROOT")
        or (Path(settings.BASE_DIR) / "private_media")
    ).expanduser()
    if not legacy_online_root.is_absolute():
        legacy_online_root = Path(settings.BASE_DIR) / legacy_online_root
    legacy_online_root = legacy_online_root.resolve()
    legacy_online_storage = FileSystemStorage(
        location=str(legacy_online_root),
        base_url=None,
    )
    _copy_rows(
        queryset=OnlineRequestAttachment.objects.using(database),
        source_storage=legacy_online_storage,
        destination_storage=destination,
        label="online-request",
        issues=issues,
    )

    # Keep every source copy intact. If any source file is absent, abort the
    # migration so the storage switch is not recorded with broken DB references.
    if issues:
        raise RuntimeError(
            "مهاجرت فایل‌های پیوست متوقف شد؛ تمام فایل‌ها در مخزن جدید کپی و از نظر هش بررسی نشدند. "
            "فایل‌های مبدأ حذف نشده‌اند. مسیر مخزن قدیمی/مجوزها را بررسی کنید و در صورت نیاز "
            "فایل‌های مفقود یا خراب را از نسخه پشتیبان بازیابی کنید. "
            f"نمونه خطاها (نوع، شناسه، مسیر، علت): {issues[:20]!r}"
        )


def noop_reverse(apps, schema_editor):
    # Old copies are intentionally retained; moving files back is not safe.
    pass


class Migration(migrations.Migration):
    # File copying can be lengthy; keep it outside a long-running DB transaction.
    # Copies are verified and retained so a failed/retried migration is safe.
    atomic = False

    dependencies = [
        ("secretariat", "0007_normalize_registration_numbers"),
    ]

    operations = [
        migrations.RunPython(
            copy_existing_attachments_to_private_storage,
            reverse_code=noop_reverse,
        ),
        migrations.AlterField(
            model_name="letterattachment",
            name="file",
            field=models.FileField(
                storage=PrivateOnlineRequestStorage(),
                upload_to=letter_attachment_upload_to,
                verbose_name="فایل",
            ),
        ),
    ]
