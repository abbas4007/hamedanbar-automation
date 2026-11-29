from __future__ import annotations

import re
import time

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


PHOTO_TTL_SECONDS = 30 * 60

VALID_FILENAME = re.compile(
    r"^[a-f0-9]{32}\.(?:jpg|jpeg|png|webp)$"
)


class Command(BaseCommand):
    help = "Remove expired temporary lawyer photo imports."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Only report expired files without deleting them.",
        )

    def handle(self, *args, **options):
        root_value = getattr(
            settings,
            "UPLOAD_QUARANTINE_ROOT",
            Path(settings.BASE_DIR) / "private_quarantine",
        )

        root = Path(root_value).expanduser()

        if root.is_symlink():
            raise CommandError(
                "مسیر قرنطینه معتبر نیست."
            )

        root = root.resolve()

        media_root_value = getattr(settings, "MEDIA_ROOT", None)

        if media_root_value:
            media_root = Path(media_root_value).expanduser().resolve()

            if root == media_root or root.is_relative_to(media_root):
                raise CommandError(
                    "مسیر قرنطینه نباید داخل MEDIA_ROOT باشد."
                )

        staging_root = root / "lawyer-photo-imports"

        if not staging_root.exists():
            self.stdout.write(
                self.style.SUCCESS(
                    "پوشه‌ای برای تصاویر موقت پیدا نشد."
                )
            )
            return

        if staging_root.is_symlink():
            raise CommandError(
                "مسیر تصاویر موقت معتبر نیست."
            )

        staging_root = staging_root.resolve()

        if not staging_root.is_relative_to(root):
            raise CommandError(
                "مسیر تصاویر موقت خارج از محدوده مجاز است."
            )

        cutoff = time.time() - PHOTO_TTL_SECONDS

        inspected = 0
        expired = 0
        deleted = 0
        failed = 0

        dry_run = options["dry_run"]

        for user_directory in staging_root.iterdir():

            if (
                user_directory.is_symlink()
                or not user_directory.is_dir()
                or not user_directory.name.isdigit()
            ):
                continue

            resolved_user_directory = user_directory.resolve()

            if not resolved_user_directory.is_relative_to(staging_root):
                continue

            for file_path in user_directory.iterdir():

                if file_path.is_symlink() or not file_path.is_file():
                    continue

                if not VALID_FILENAME.fullmatch(file_path.name):
                    continue

                inspected += 1

                try:
                    if file_path.stat().st_mtime >= cutoff:
                        continue

                    expired += 1

                    if not dry_run:
                        file_path.unlink()
                        deleted += 1

                except OSError:
                    failed += 1
                    self.stderr.write(
                        f"حذف فایل ناموفق بود: {file_path.name}"
                    )

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"پیش‌نمایش: {expired} فایل منقضی‌شده برای حذف پیدا شد."
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"پاک‌سازی انجام شد؛ {deleted} فایل حذف شد."
                )
            )

        self.stdout.write(f"فایل‌های بررسی‌شده: {inspected}")
        self.stdout.write(f"فایل‌های منقضی‌شده: {expired}")
        self.stdout.write(f"خطاهای حذف: {failed}")