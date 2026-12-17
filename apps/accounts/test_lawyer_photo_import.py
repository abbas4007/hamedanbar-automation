from __future__ import annotations

import shutil
import tempfile
import zlib
import io

from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

# PHOTO_SUFFIX_JPEG_TEST_FIX_V1
from django.urls import reverse

from apps.members.models import MemberProfile

from apps.accounts.lawyer_photo_import import (
    stage_photo_batch,
    preview_photo_batch,
    commit_photo_batch,
    delete_photo_batch,
)


def png_chunk(kind, payload):
    crc = zlib.crc32(kind)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return (
        len(payload).to_bytes(4, "big")
        + kind
        + payload
        + crc.to_bytes(4, "big")
    )


def valid_png():
    ihdr = (
        (1).to_bytes(4, "big")
        + (1).to_bytes(4, "big")
        + bytes([8, 2, 0, 0, 0])
    )
    image_data = zlib.compress(b"\x00\x10\x20\x30")

    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", image_data)
        + png_chunk(b"IEND", b"")
    )


def valid_jpeg():
    """Return a real, tiny JPEG accepted by the shared image validator."""
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), (255, 255, 255)).save(
        buffer,
        format="JPEG",
        quality=80,
    )
    return buffer.getvalue()


class LawyerPhotoImportServiceTests(TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        root = Path(self.temp.name)

        self.override = override_settings(
            DEBUG=True,
            UPLOAD_QUARANTINE_ROOT=root / "private_quarantine",
            MEDIA_ROOT=root / "public_media",
            CLAMAV_ENABLED=False,
            CLAMAV_REQUIRED=False,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        # Isolate the existing private photo storage for these tests.
        self.storage = MemberProfile._meta.get_field(
            "profile_photo"
        ).storage

        private_root = root / "private_media"
        self.storage._location = str(private_root)

        for key in ("base_location", "location"):
            self.storage.__dict__.pop(key, None)

        self.private_root = private_root

        User = get_user_model()

        self.user = User.objects.create_lawyer(
            mobile="09120000161",
            first_name="آزمایشی",
            last_name="وکیل اول",
        )

        self.profile = MemberProfile.objects.create(
            user=self.user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="CASE-061",
        )

    def upload(self, filename, content=None):
        suffix = Path(filename).suffix.lower()
        if suffix in {".jpg", ".jpeg"}:
            default_content = valid_jpeg()
            content_type = "image/jpeg"
        elif suffix == ".webp":
            buffer = io.BytesIO()
            Image.new("RGB", (2, 2), (255, 255, 255)).save(
                buffer,
                format="WEBP",
                quality=80,
            )
            default_content = buffer.getvalue()
            content_type = "image/webp"
        else:
            default_content = valid_png()
            content_type = "image/png"

        return SimpleUploadedFile(
            filename,
            content if content is not None else default_content,
            content_type=content_type,
        )

    def stage(self, uploads):
        entries = stage_photo_batch(
            uploads,
            self.user.pk,
        )

        self.addCleanup(
            delete_photo_batch,
            entries,
            self.user.pk,
        )

        return entries

    def test_photo_matches_lawyer_by_case_number(self):
        entries = self.stage([
            self.upload("CASE-061.png"),
        ])

        results = preview_photo_batch(
            entries,
            self.user.pk,
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "matched")
        self.assertEqual(
            results[0]["profile"].pk,
            self.profile.pk,
        )
        self.assertFalse(results[0]["has_existing_photo"])

        self.profile.refresh_from_db()
        self.assertFalse(self.profile.profile_photo)

    def test_short_numeric_filename_matches_zero_padded_four_digit_suffix(self):
        User = get_user_model()
        target_user = User.objects.create_lawyer(
            mobile="09120000162",
            first_name="وکیل",
            last_name="شماره یک",
        )
        target_profile = MemberProfile.objects.create(
            user=target_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="1405203013120001",
        )

        entries = self.stage([self.upload("1.jpg")])
        self.assertEqual(entries[0]["case_number"], "0001")

        results = preview_photo_batch(entries, self.user.pk)
        self.assertEqual(results[0]["status"], "matched")
        self.assertEqual(results[0]["profile"].pk, target_profile.pk)
        self.assertEqual(results[0]["license_number"], "0001")

    def test_legacy_staged_short_filename_is_normalized_during_preview(self):
        User = get_user_model()
        target_user = User.objects.create_lawyer(
            mobile="09120000162",
            first_name="وکیل",
            last_name="شماره بیست‌ودو",
        )
        target_profile = MemberProfile.objects.create(
            user=target_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="1405203013120022",
        )

        entries = self.stage([self.upload("22.jpg")])
        # Simulate the session payload created by the pre-patch uploader.
        entries[0]["case_number"] = "22"

        results = preview_photo_batch(entries, self.user.pk)
        self.assertEqual(results[0]["status"], "matched")
        self.assertEqual(results[0]["profile"].pk, target_profile.pk)

    def test_duplicate_four_digit_suffix_is_marked_ambiguous(self):
        User = get_user_model()
        first_user = User.objects.create_lawyer(
            mobile="09120000162",
            first_name="وکیل",
            last_name="اول",
        )
        second_user = User.objects.create_lawyer(
            mobile="09120000163",
            first_name="وکیل",
            last_name="دوم",
        )
        MemberProfile.objects.create(
            user=first_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="1405203013121234",
        )
        MemberProfile.objects.create(
            user=second_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="1405203013991234",
        )

        entries = self.stage([self.upload("1234.jpg")])
        results = preview_photo_batch(entries, self.user.pk)
        self.assertEqual(results[0]["status"], "ambiguous")
        self.assertIsNone(results[0]["profile"])

    def test_short_suffix_photo_can_be_committed(self):
        User = get_user_model()
        target_user = User.objects.create_lawyer(
            mobile="09120000162",
            first_name="وکیل",
            last_name="شماره بیست‌ودو",
        )
        target_profile = MemberProfile.objects.create(
            user=target_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="1405203013120022",
        )

        entries = self.stage([self.upload("22.jpg")])
        result = commit_photo_batch(entries, self.user.pk)
        target_profile.refresh_from_db()

        self.assertTrue(result["committed"])
        self.assertEqual(result["matched_count"], 1)
        self.assertTrue(target_profile.profile_photo)

    def test_unknown_case_number_is_reported(self):
        entries = self.stage([
            self.upload("UNKNOWN-999.png"),
        ])

        results = preview_photo_batch(
            entries,
            self.user.pk,
        )

        self.assertEqual(results[0]["status"], "not_found")
        self.assertIsNone(results[0]["profile"])

    def test_duplicate_case_numbers_in_batch_are_rejected(self):
        with self.assertRaises(ValidationError):
            stage_photo_batch(
                [
                    self.upload("CASE-061.png"),
                    self.upload("CASE-061.jpg"),
                ],
                self.user.pk,
            )

        staging_root = (
            Path(self.temp.name)
            / "private_quarantine"
            / "lawyer-photo-imports"
            / str(self.user.pk)
        )

        if staging_root.exists():
            self.assertEqual(list(staging_root.iterdir()), [])

    def test_invalid_png_is_rejected(self):
        with self.assertRaises(ValidationError):
            stage_photo_batch(
                [
                    self.upload(
                        "CASE-061.png",
                        b"\x89PNG\r\n\x1a\ninvalid-image",
                    )
                ],
                self.user.pk,
            )

    def test_existing_photo_requires_explicit_replacement(self):
        self.profile.profile_photo.save(
            "old.png",
            ContentFile(valid_png()),
            save=True,
        )

        old_name = self.profile.profile_photo.name
        old_path = self.storage.path(old_name)

        entries = self.stage([
            self.upload("CASE-061.png"),
        ])

        with self.assertRaises(ValidationError):
            commit_photo_batch(
                entries,
                self.user.pk,
                replace_existing=False,
            )

        self.profile.refresh_from_db()

        self.assertEqual(
            self.profile.profile_photo.name,
            old_name,
        )
        self.assertTrue(Path(old_path).exists())

    def test_replacement_commits_and_deletes_old_photo(self):
        self.profile.profile_photo.save(
            "old.png",
            ContentFile(valid_png()),
            save=True,
        )

        old_name = self.profile.profile_photo.name
        old_path = self.storage.path(old_name)

        entries = self.stage([
            self.upload("CASE-061.png"),
        ])

        with self.captureOnCommitCallbacks(execute=True):
            result = commit_photo_batch(
                entries,
                self.user.pk,
                replace_existing=True,
            )

        self.profile.refresh_from_db()

        new_name = self.profile.profile_photo.name

        self.assertNotEqual(old_name, new_name)
        self.assertTrue(self.storage.exists(new_name))
        self.assertFalse(Path(old_path).exists())

        self.assertEqual(result["committed"], True)
        self.assertEqual(result["replaced_count"], 1)
        self.assertEqual(result["new_photo_count"], 0)

    def test_failure_rolls_back_entire_batch_and_preserves_old_photo(self):
        User = get_user_model()

        second_user = User.objects.create_lawyer(
            mobile="09120000162",
            first_name="آزمایشی",
            last_name="وکیل دوم",
        )

        second_profile = MemberProfile.objects.create(
            user=second_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="CASE-062",
        )

        self.profile.profile_photo.save(
            "old.png",
            ContentFile(valid_png()),
            save=True,
        )

        old_name = self.profile.profile_photo.name
        old_path = self.storage.path(old_name)

        entries = self.stage([
            self.upload("CASE-061.png"),
            self.upload("CASE-062.png"),
        ])

        original_save = MemberProfile.save

        def failing_save(instance, *args, **kwargs):
            update_fields = kwargs.get("update_fields") or ()

            if (
                instance.pk == second_profile.pk
                and "profile_photo" in update_fields
            ):
                raise RuntimeError("Simulated database failure")

            return original_save(instance, *args, **kwargs)

        with patch.object(
            MemberProfile,
            "save",
            new=failing_save,
        ):
            with self.assertRaises(RuntimeError):
                commit_photo_batch(
                    entries,
                    self.user.pk,
                    replace_existing=True,
                )

        self.profile.refresh_from_db()
        second_profile.refresh_from_db()

        # First profile must still reference its previous image.
        self.assertEqual(
            self.profile.profile_photo.name,
            old_name,
        )
        self.assertTrue(Path(old_path).exists())

        # Second profile must not contain a partially committed image.
        self.assertFalse(second_profile.profile_photo)

        # No newly stored image may remain after rollback.
        stored_files = [
            item.relative_to(self.private_root).as_posix()
            for item in self.private_root.rglob("*")
            if item.is_file()
        ]

        self.assertEqual(stored_files, [old_name])