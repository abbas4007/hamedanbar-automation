from __future__ import annotations

# HMB_PRIVATE_ZIP_STORAGE_TESTS_V2

import random
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings

from apps.members.private_storage import PrivateMemberProfileStorage
from apps.secretariat.private_storage import PrivateOnlineRequestStorage


# HMB_PRIVATE_ZIP_AUDIT_TEST_MOCK_FIX_V1
class ZipAtRestStorageTests(SimpleTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name)
        self.project_root = base / "project"
        self.public_media = self.project_root / "media"
        self.private_root = base / "private-media"
        self.project_root.mkdir(parents=True)
        self.public_media.mkdir(parents=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def settings(self, *, enabled=True):
        return override_settings(
            BASE_DIR=self.project_root,
            MEDIA_ROOT=self.public_media,
            PRIVATE_MEDIA_ROOT=self.private_root,
            PRIVATE_MEDIA_ZIP_AT_REST=enabled,
        )

    def test_online_request_storage_compresses_and_reads_original_payload(self):
        payload = (b"legal attachment text with repeated content. " * 8000)
        with self.settings(enabled=True):
            storage = PrivateOnlineRequestStorage()
            logical_name = storage.save(
                "online-requests/1/notice.pdf",
                ContentFile(payload, name="notice.pdf"),
            )

            physical_archive = self.private_root / f"{logical_name}.zip"
            self.assertTrue(physical_archive.is_file())
            self.assertFalse((self.private_root / logical_name).exists())
            self.assertTrue(storage.exists(logical_name))
            self.assertEqual(storage.size(logical_name), len(payload))
            with storage.open(logical_name, "rb") as stored:
                self.assertEqual(stored.read(), payload)
            with self.assertRaises(NotImplementedError):
                storage.path(logical_name)

            storage.delete(logical_name)
            self.assertFalse(storage.exists(logical_name))
            self.assertFalse(physical_archive.exists())

    def test_already_compressed_or_incompressible_content_stays_plain(self):
        payload = random.Random(2026).randbytes(8192)
        with self.settings(enabled=True):
            storage = PrivateOnlineRequestStorage()
            name = storage.save("photos/random.webp", ContentFile(payload, name="random.webp"))
            physical_file = self.private_root / name
            self.assertTrue(physical_file.is_file())
            self.assertFalse((self.private_root / f"{name}.zip").exists())
            self.assertEqual(storage.path(name), str(physical_file))
            with storage.open(name, "rb") as stored:
                self.assertEqual(stored.read(), payload)

    def test_incompressible_large_pdf_is_kept_plain_instead_of_growing_inside_zip(self):
        payload = random.Random(44).randbytes(512 * 1024)
        with self.settings(enabled=True):
            storage = PrivateOnlineRequestStorage()
            name = storage.save("letters/random.pdf", ContentFile(payload, name="random.pdf"))
            self.assertTrue((self.private_root / name).is_file())
            self.assertFalse((self.private_root / f"{name}.zip").exists())
            with storage.open(name, "rb") as stored:
                self.assertEqual(stored.read(), payload)

    def test_development_default_keeps_uploads_uncompressed(self):
        payload = b"development upload" * 1000
        with self.settings(enabled=False):
            storage = PrivateOnlineRequestStorage()
            name = storage.save("dev/sample.txt", ContentFile(payload, name="sample.txt"))
            self.assertTrue((self.private_root / name).is_file())
            self.assertFalse((self.private_root / f"{name}.zip").exists())
            with storage.open(name, "rb") as stored:
                self.assertEqual(stored.read(), payload)

    def test_small_pdf_skips_compression_to_avoid_needlessly_spending_cpu(self):
        payload = b"small pdf-like payload" * 200
        with self.settings(enabled=True):
            storage = PrivateOnlineRequestStorage()
            name = storage.save("letters/small.pdf", ContentFile(payload, name="small.pdf"))
            self.assertTrue((self.private_root / name).is_file())
            self.assertFalse((self.private_root / f"{name}.zip").exists())

    def test_legacy_uncompressed_files_remain_readable_when_zip_mode_is_enabled(self):
        payload = b"legacy private attachment"
        with self.settings(enabled=True):
            storage = PrivateOnlineRequestStorage()
            name = "legacy/old.pdf"
            legacy_path = Path(storage.path(name))
            legacy_path.parent.mkdir(parents=True, exist_ok=True)
            legacy_path.write_bytes(payload)

            self.assertTrue(storage.exists(name))
            self.assertEqual(storage.size(name), len(payload))
            with storage.open(name, "rb") as stored:
                self.assertEqual(stored.read(), payload)

    def test_member_profile_storage_keeps_precompressed_image_formats_plain(self):
        payload = b"profile image bytes " * 2000
        with self.settings(enabled=True), patch(
            "apps.auditlog.services.note_profile_photo_storage_write"
        ), patch(
            "apps.auditlog.services.note_profile_photo_storage_delete"
        ):
            storage = PrivateMemberProfileStorage()
            name = storage.save("member-profiles/7/avatar.webp", ContentFile(payload, name="avatar.webp"))
            self.assertTrue((self.private_root / name).is_file())
            self.assertFalse((self.private_root / f"{name}.zip").exists())
            with storage.open(name, "rb") as stored:
                self.assertEqual(stored.read(), payload)
            storage.delete(name)
            self.assertFalse(storage.exists(name))


class DeploymentStoragePolicyTests(SimpleTestCase):
    def test_private_storage_classes_keep_their_deconstructible_import_paths(self):
        self.assertEqual(
            f"{PrivateMemberProfileStorage.__module__}.{PrivateMemberProfileStorage.__name__}",
            "apps.members.private_storage.PrivateMemberProfileStorage",
        )
        self.assertEqual(
            f"{PrivateOnlineRequestStorage.__module__}.{PrivateOnlineRequestStorage.__name__}",
            "apps.secretariat.private_storage.PrivateOnlineRequestStorage",
        )
