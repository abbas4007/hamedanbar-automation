from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.secretariat.clamav import ClamAVUnavailable, _quarantine_directory
from apps.secretariat.private_storage import PrivateOnlineRequestStorage


# HMB_PRIVATE_UPLOAD_QUARANTINE_ROOT_TESTS_V1
class PrivateUploadQuarantineRootTests(SimpleTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.project = self.base / "project"
        self.media = self.project / "media"
        self.project.mkdir()
        self.media.mkdir()
        self.private = self.base / "private_media"

    def tearDown(self):
        self.temp.cleanup()

    def test_default_quarantine_uses_the_validated_private_storage_root(self):
        with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
            with override_settings(
                BASE_DIR=self.project,
                MEDIA_ROOT=self.media,
                PRIVATE_MEDIA_ROOT=None,
                UPLOAD_QUARANTINE_ROOT=None,
            ):
                root = _quarantine_directory()
                expected = Path(PrivateOnlineRequestStorage().location) / ".quarantine"
                self.assertEqual(root, expected.resolve())
                self.assertFalse(root.is_relative_to(self.project.resolve()))
                self.assertFalse(root.is_relative_to(self.media.resolve()))
                self.assertTrue(root.is_dir())

    def test_rejects_quarantine_inside_project_without_creating_it(self):
        bad_root = self.project / "private-quarantine"
        with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
            with override_settings(
                BASE_DIR=self.project,
                MEDIA_ROOT=self.media,
                PRIVATE_MEDIA_ROOT=self.private,
                UPLOAD_QUARANTINE_ROOT=bad_root,
            ):
                with self.assertRaises(ClamAVUnavailable):
                    _quarantine_directory()
        self.assertFalse(bad_root.exists())

    def test_rejects_quarantine_inside_public_media_without_creating_it(self):
        bad_root = self.media / ".quarantine"
        with override_settings(
            BASE_DIR=self.project,
            MEDIA_ROOT=self.media,
            PRIVATE_MEDIA_ROOT=self.private,
            UPLOAD_QUARANTINE_ROOT=bad_root,
        ):
            with self.assertRaises(ClamAVUnavailable):
                _quarantine_directory()
        self.assertFalse(bad_root.exists())

    def test_invalid_private_storage_root_fails_closed(self):
        with patch.dict(os.environ, {"PRIVATE_MEDIA_ROOT": ""}):
            with override_settings(
                BASE_DIR=self.project,
                MEDIA_ROOT=self.media,
                PRIVATE_MEDIA_ROOT=self.project / "private",
                UPLOAD_QUARANTINE_ROOT=None,
            ):
                with self.assertRaises(ClamAVUnavailable):
                    _quarantine_directory()
