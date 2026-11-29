from __future__ import annotations

import tempfile
import zlib

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.members.models import MemberProfile
from apps.accounts.staff_lawyer_photo_views import SESSION_KEY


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


class StaffLawyerPhotoViewTests(TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        root = Path(self.temp.name)

        self.settings_override = override_settings(
            DEBUG=True,
            UPLOAD_QUARANTINE_ROOT=root / "private_quarantine",
            MEDIA_ROOT=root / "public_media",
            CLAMAV_ENABLED=False,
            CLAMAV_REQUIRED=False,
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        User = get_user_model()

        self.admin = User.objects.create(
            username="photo-admin",
            is_active=True,
            is_staff=True,
            is_superuser=True,
        )

        self.lawyer = User.objects.create_lawyer(
            mobile="09120000171",
            first_name="آزمایشی",
            last_name="وکیل عکس",
        )

        self.profile = MemberProfile.objects.create(
            user=self.lawyer,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="CASE-171",
        )

        self.client.force_login(self.admin)

        self.url = reverse("accounts:staff_lawyer_photos")

    def upload(self):
        return SimpleUploadedFile(
            "CASE-171.png",
            valid_png(),
            content_type="image/png",
        )

    def stage_batch(self):
        response = self.client.post(
            self.url,
            {"photos": [self.upload()]},
        )

        self.assertEqual(response.status_code, 302)

        return self.client.session[SESSION_KEY]

    def test_anonymous_user_cannot_access_photo_management(self):
        self.client.logout()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            reverse("accounts:staff_login"),
            response.url,
        )

    def test_regular_staff_cannot_access_photo_management(self):
        User = get_user_model()

        staff = User.objects.create(
            username="regular-photo-staff",
            is_active=True,
            is_staff=True,
            is_superuser=False,
        )

        self.client.force_login(staff)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_admin_can_upload_and_preview_matched_photo(self):
        batch = self.stage_batch()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "پیش‌نمایش تطبیق تصاویر")
        self.assertContains(response, "وکیل پیدا شد")
        self.assertContains(response, "CASE-171")

        self.assertEqual(len(batch["entries"]), 1)

    def test_photo_preview_is_private_and_returns_valid_png(self):
        batch = self.stage_batch()
        token = batch["entries"][0]["token"]

        preview_url = reverse(
            "accounts:staff_lawyer_photo_preview",
            kwargs={"token": token},
        )

        response = self.client.get(preview_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

        content = b"".join(response.streaming_content)
        self.assertTrue(content.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_regular_staff_cannot_access_private_photo_preview(self):
        batch = self.stage_batch()
        token = batch["entries"][0]["token"]

        preview_url = reverse(
            "accounts:staff_lawyer_photo_preview",
            kwargs={"token": token},
        )

        User = get_user_model()

        staff = User.objects.create(
            username="unauthorized-photo-viewer",
            is_active=True,
            is_staff=True,
            is_superuser=False,
        )

        self.client.force_login(staff)

        response = self.client.get(preview_url)

        self.assertEqual(response.status_code, 403)

    def test_regular_staff_cannot_commit_photo_batch(self):
        User = get_user_model()

        staff = User.objects.create(
            username="unauthorized-photo-committer",
            is_active=True,
            is_staff=True,
            is_superuser=False,
        )

        self.client.force_login(staff)

        commit_url = reverse("accounts:staff_lawyer_photo_commit")

        response = self.client.post(
            commit_url,
            {"confirm_photos": "1"},
        )

        self.assertEqual(response.status_code, 403)

        self.profile.refresh_from_db()
        self.assertFalse(self.profile.profile_photo)