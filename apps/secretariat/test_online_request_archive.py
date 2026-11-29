from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from apps.secretariat.online_request_archive import (
    ArchiveSizeLimitError,
    EmptyArchiveError,
    create_online_request_archive,
)


class LocalFileField:
    def __init__(self, path: Path):
        self.path = path

    def open(self, mode="rb"):
        return self.path.open(mode)


class OnlineRequestArchiveTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_attachment(self, name, content):
        path = self.root / f"source-{len(list(self.root.iterdir()))}.bin"
        path.write_bytes(content)
        return SimpleNamespace(
            original_name=name,
            size=len(content),
            file=LocalFileField(path),
        )

    def test_archive_keeps_content_and_flattens_untrusted_paths(self):
        first = self.make_attachment("../../گزارش.pdf", b"first-content")
        second = self.make_attachment(r"C:\\private\\گزارش.pdf", b"second-content")

        archive_file, count, total_size = create_online_request_archive(
            [first, second],
            max_total_size=1024,
        )
        try:
            with zipfile.ZipFile(archive_file) as archive:
                self.assertEqual(count, 2)
                self.assertEqual(total_size, len(b"first-content") + len(b"second-content"))
                self.assertEqual(archive.namelist(), ["گزارش.pdf", "گزارش (2).pdf"])
                self.assertEqual(archive.read("گزارش.pdf"), b"first-content")
                self.assertEqual(archive.read("گزارش (2).pdf"), b"second-content")
        finally:
            archive_file.close()

    def test_actual_content_size_is_enforced_even_if_metadata_is_wrong(self):
        attachment = self.make_attachment("large.bin", b"0123456789")
        attachment.size = 1

        with self.assertRaises(ArchiveSizeLimitError):
            create_online_request_archive([attachment], max_total_size=5)

    def test_declared_total_size_is_rejected_before_reading_files(self):
        attachment = self.make_attachment("large.bin", b"0123456789")

        with self.assertRaises(ArchiveSizeLimitError):
            create_online_request_archive([attachment], max_total_size=5)

    def test_empty_attachment_list_is_rejected(self):
        with self.assertRaises(EmptyArchiveError):
            create_online_request_archive([], max_total_size=1024)
