import tempfile
import time

from pathlib import Path
from io import StringIO

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings


class CleanupLawyerPhotoImportsTests(SimpleTestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "private_quarantine"

        self.override = override_settings(
            UPLOAD_QUARANTINE_ROOT=self.root,
            MEDIA_ROOT=Path(self.temp.name) / "media",
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.user_dir = (
            self.root / "lawyer-photo-imports" / "123"
        )
        self.user_dir.mkdir(parents=True)

    def make_file(self, name, age_seconds):
        path = self.user_dir / name
        path.write_bytes(b"test")

        old_time = time.time() - age_seconds
        import os
        os.utime(path, (old_time, old_time))

        return path

    def test_expired_photo_is_deleted_and_recent_photo_is_preserved(self) :
        expired = self.make_file(
            "a" * 32 + ".jpg",
            60 * 60,
        )
        expired_webp = self.make_file(
            "d" * 32 + ".webp",
            60 * 60,
        )
        recent = self.make_file(
            "b" * 32 + ".png",
            60,
        )

        output = StringIO()

        call_command(
            "cleanup_lawyer_photo_imports",
            stdout = output,
        )

        self.assertFalse(expired.exists())
        self.assertFalse(expired_webp.exists())
        self.assertTrue(recent.exists())

    def test_dry_run_does_not_delete_expired_photo(self):
        expired = self.make_file(
            "c" * 32 + ".jpg",
            60 * 60,
        )

        call_command(
            "cleanup_lawyer_photo_imports",
            dry_run=True,
            stdout=StringIO(),
        )

        self.assertTrue(expired.exists())

    def test_unrecognized_files_are_preserved(self):
        unknown = self.make_file(
            "important.txt",
            60 * 60,
        )

        call_command(
            "cleanup_lawyer_photo_imports",
            stdout=StringIO(),
        )

        self.assertTrue(unknown.exists())

    def test_command_rejects_quarantine_inside_media_root(self):
        media = Path(self.temp.name) / "media"

        with override_settings(
            MEDIA_ROOT=media,
            UPLOAD_QUARANTINE_ROOT=media / "private_quarantine",
        ):
            with self.assertRaises(CommandError):
                call_command(
                    "cleanup_lawyer_photo_imports",
                    stdout=StringIO(),
                )