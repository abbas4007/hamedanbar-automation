from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.members.private_storage import PrivateMemberProfileStorage


class PrivateMemberProfileStorageTests(SimpleTestCase):
    def test_default_root_matches_shared_private_storage_location(self):
        with TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
                with override_settings(
                    BASE_DIR=project,
                    MEDIA_ROOT=project / "public_media",
                    PRIVATE_MEDIA_ROOT=None,
                ):
                    storage = PrivateMemberProfileStorage()
                    self.assertEqual(Path(storage.location), project.parent / "private_media")

    def test_explicit_private_media_setting_is_used(self):
        with TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            private_root = Path(temp) / "dedicated-private"
            with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
                with override_settings(
                    BASE_DIR=project,
                    MEDIA_ROOT=project / "public_media",
                    PRIVATE_MEDIA_ROOT=private_root,
                ):
                    self.assertEqual(Path(PrivateMemberProfileStorage().location), private_root)

    def test_environment_private_root_is_used(self):
        with TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            private_root = Path(temp) / "environment-private"
            with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": str(private_root)}):
                with override_settings(
                    BASE_DIR=project,
                    MEDIA_ROOT=project / "public_media",
                    PRIVATE_MEDIA_ROOT=None,
                ):
                    self.assertEqual(Path(PrivateMemberProfileStorage().location), private_root)

    def test_rejects_root_inside_project(self):
        with TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
                with override_settings(
                    BASE_DIR=project,
                    MEDIA_ROOT=project / "public_media",
                    PRIVATE_MEDIA_ROOT=project / "private_media",
                ):
                    with self.assertRaises(ImproperlyConfigured):
                        _ = PrivateMemberProfileStorage().location

    def test_rejects_overlap_with_public_media_root(self):
        with TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            public_media = Path(temp) / "public_media"
            with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
                with override_settings(
                    BASE_DIR=project,
                    MEDIA_ROOT=public_media,
                    PRIVATE_MEDIA_ROOT=public_media / "private",
                ):
                    with self.assertRaises(ImproperlyConfigured):
                        _ = PrivateMemberProfileStorage().location

    def test_private_storage_has_restricted_modes_and_no_public_url(self):
        storage = PrivateMemberProfileStorage()
        self.assertEqual(storage.file_permissions_mode, 0o600)
        self.assertEqual(storage.directory_permissions_mode, 0o700)
        with self.assertRaisesRegex(ValueError, "private"):
            storage.url("member-profiles/1/example.webp")

    def test_explicit_test_location_override_is_respected(self):
        with TemporaryDirectory() as temp:
            custom_root = Path(temp) / "test-private"
            storage = PrivateMemberProfileStorage()
            storage._location = str(custom_root)
            self.assertEqual(Path(storage.location), custom_root)
