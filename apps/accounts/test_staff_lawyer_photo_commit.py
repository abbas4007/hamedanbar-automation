from __future__ import annotations

import tempfile
import zlib

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.staff_lawyer_photo_views import SESSION_KEY
from apps.accounts.lawyer_photo_import import _photo_path
from apps.members.models import MemberProfile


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


class StaffLawyerPhotoCommitViewTests(TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        root = Path(self.temp.name)

        self.settings_override = override_settings(
            DEBUG=True,
            UPLOAD_QUARANTINE_ROOT=root / "private_quarantine",
            PRIVATE_MEDIA_ROOT=root / "private_media",
            MEDIA_ROOT=root / "public_media",
            CLAMAV_ENABLED=False,
            CLAMAV_REQUIRED=False,
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        # Isolate the existing private storage for this test class.
        self.storage = MemberProfile._meta.get_field(
            "profile_photo"
        ).storage

        self.original_storage_location = self.storage._location
        self.storage._location = str(root / "private_media")
        self.storage.__dict__.pop("location", None)
        self.storage.__dict__.pop("base_location", None)

        self.addCleanup(self.restore_storage)

        User = get_user_model()

        self.admin = User.objects.create(
            username="photo-commit-admin",
            is_active=True,
            is_staff=True,
            is_superuser=True,
        )

        self.lawyer = User.objects.create_lawyer(
            mobile="09120000181",
            first_name="آزمایشی",
            last_name="وکیل پنل",
        )

        self.profile = MemberProfile.objects.create(
            user=self.lawyer,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="CASE-181",
        )

        self.client.force_login(self.admin)

        self.management_url = reverse(
            "accounts:staff_lawyer_photos"
        )
        self.commit_url = reverse(
            "accounts:staff_lawyer_photo_commit"
        )

    def restore_storage(self):
        self.storage._location = self.original_storage_location
        self.storage.__dict__.pop("location", None)
        self.storage.__dict__.pop("base_location", None)

    def upload(self):
        return SimpleUploadedFile(
            "CASE-181.png",
            valid_png(),
            content_type="image/png",
        )

    def stage_photo(self):
        response = self.client.post(
            self.management_url,
            {"photos": [self.upload()]},
        )

        self.assertEqual(response.status_code, 302)

        batch = self.client.session[SESSION_KEY]
        entry = batch["entries"][0]

        staged_path = _photo_path(
            self.admin.pk,
            entry["token"],
            entry["suffix"],
        )

        self.assertTrue(staged_path.is_file())

        return entry, staged_path

    def test_admin_can_commit_photo_through_management_view(self):
        entry, staged_path = self.stage_photo()

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.commit_url,
                {"confirm_photos": "1"},
            )

        self.assertEqual(response.status_code, 302)

        self.profile.refresh_from_db()

        self.assertTrue(self.profile.profile_photo)
        self.assertTrue(
            self.storage.exists(self.profile.profile_photo.name)
        )

        self.assertFalse(staged_path.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

        self.assertEqual(
            self.profile.license_number,
            entry["case_number"],
        )

    def test_existing_photo_is_preserved_without_replacement_approval(self):
        self.profile.profile_photo.save(
            "old.png",
            ContentFile(valid_png()),
            save=True,
        )

        old_name = self.profile.profile_photo.name
        old_path = Path(self.storage.path(old_name))

        entry, staged_path = self.stage_photo()

        response = self.client.post(
            self.commit_url,
            {"confirm_photos": "1"},
        )

        self.assertEqual(response.status_code, 302)

        self.profile.refresh_from_db()

        self.assertEqual(
            self.profile.profile_photo.name,
            old_name,
        )

        self.assertTrue(old_path.exists())
        self.assertTrue(staged_path.exists())

        # The manager can still review the same pending batch.
        self.assertIn(SESSION_KEY, self.client.session)