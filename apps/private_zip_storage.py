"""Transparent ZIP-at-rest support for private FileSystemStorage backends.

Logical FileField names remain unchanged. A stored object is written as
``<logical-name>.zip`` only when DEFLATE saves a meaningful amount of disk;
otherwise it remains a normal file. Readers support both new ZIP objects and
legacy uncompressed objects, so the feature can be enabled without a migration.
"""
from __future__ import annotations

# HMB_PRIVATE_ZIP_STORAGE_V2

import os
import tempfile
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.files import File


_ARCHIVE_MEMBER = "payload"
_ARCHIVE_SUFFIX = ".zip"
_MIN_SAVING_BYTES = 256
_MIN_SAVING_RATIO = 0.02
_CHUNK_SIZE = 1024 * 1024
_MIN_INPUT_SIZE = 128 * 1024
# Based on the project's current upload allowlist, PDF is the only supported
# attachment format that may benefit from an outer DEFLATE pass. PNG/JPEG and
# OOXML documents (DOCX/XLSX) already contain compressed data.
_COMPRESSIBLE_EXTENSIONS = {".pdf"}


class _ZipMemberReader:
    """File-like wrapper keeping the ZipFile alive while its member is read."""

    mode = "rb"

    def __init__(self, archive: ZipFile, member) -> None:
        self._archive = archive
        self._member = member
        self.name = getattr(member, "name", _ARCHIVE_MEMBER)

    @property
    def closed(self) -> bool:
        return self._member.closed

    def read(self, size: int = -1):
        return self._member.read(size)

    def readinto(self, buffer):
        data = self._member.read(len(buffer))
        size = len(data)
        buffer[:size] = data
        return size

    def readline(self, size: int = -1):
        return self._member.readline(size)

    def seek(self, offset: int, whence: int = 0):
        return self._member.seek(offset, whence)

    def tell(self):
        return self._member.tell()

    def readable(self) -> bool:
        return self._member.readable()

    def seekable(self) -> bool:
        # DEFLATE streams technically support seeking, but probing SEEK_END
        # forces a full inflate. FileResponse does that to calculate
        # Content-Length, then streams the file a second time. Advertise this
        # reader as non-seekable so downloads are streamed once; explicit
        # seek() remains available for Django File callers that need rewinding.
        return False

    def close(self) -> None:
        try:
            self._member.close()
        finally:
            self._archive.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False

    def __getattr__(self, name):
        return getattr(self._member, name)


class ZipAtRestStorageMixin:
    """Add transparent, savings-aware ZIP storage to a private FileSystemStorage.

    ``PRIVATE_MEDIA_ZIP_AT_REST`` defaults to False, intentionally preserving
    the ordinary local development workflow. Production settings opt in.
    """

    def _zip_at_rest_enabled(self) -> bool:
        return bool(getattr(settings, "PRIVATE_MEDIA_ZIP_AT_REST", False))

    @staticmethod
    def _archive_name(name: str) -> str:
        return f"{name}{_ARCHIVE_SUFFIX}"

    def _physical_path(self, name: str) -> str:
        return super().path(name)

    def _physical_exists(self, name: str) -> bool:
        return os.path.lexists(self._physical_path(name))

    def exists(self, name: str) -> bool:
        return self._physical_exists(name) or self._physical_exists(self._archive_name(name))

    def _save(self, name, content):
        suffix = PurePosixPath(str(name)).suffix.lower()
        try:
            size_hint = int(getattr(content, "size", 0) or 0)
        except (TypeError, ValueError):
            size_hint = 0
        if (
            not self._zip_at_rest_enabled()
            or suffix not in _COMPRESSIBLE_EXTENSIONS
            or size_hint < _MIN_INPUT_SIZE
        ):
            return super()._save(name, content)

        # Django's UploadedFile/File objects are seekable. For unusual
        # non-seekable streams, preserve compatibility and store the original.
        try:
            content.seek(0)
        except (AttributeError, OSError, ValueError):
            return super()._save(name, content)

        original_size = 0
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as archive_stream:
            with ZipFile(
                archive_stream,
                mode="w",
                compression=ZIP_DEFLATED,
                compresslevel=1,
                allowZip64=True,
            ) as archive:
                with archive.open(_ARCHIVE_MEMBER, mode="w", force_zip64=True) as payload:
                    try:
                        if hasattr(content, "chunks"):
                            chunks = content.chunks(_CHUNK_SIZE)
                        else:
                            def read_chunks():
                                while True:
                                    chunk = content.read(_CHUNK_SIZE)
                                    if not chunk:
                                        break
                                    yield chunk
                            chunks = read_chunks()

                        for chunk in chunks:
                            if not chunk:
                                continue
                            payload.write(chunk)
                            original_size += len(chunk)
                    finally:
                        try:
                            content.seek(0)
                        except (AttributeError, OSError, ValueError):
                            pass

            archive_stream.seek(0, 2)
            archive_size = archive_stream.tell()
            minimum_saving = max(
                _MIN_SAVING_BYTES,
                int(original_size * _MIN_SAVING_RATIO),
            )

            if original_size > 0 and original_size - archive_size >= minimum_saving:
                archive_stream.seek(0)
                physical_name = self._archive_name(name)
                archive_file = File(archive_stream, name=physical_name)
                try:
                    saved_physical_name = super()._save(physical_name, archive_file)
                finally:
                    archive_file.close()
                if not saved_physical_name.endswith(_ARCHIVE_SUFFIX):
                    raise RuntimeError("Private ZIP storage returned an unexpected physical filename.")
                # The database stores the logical, uncompressed filename only.
                return saved_physical_name[: -len(_ARCHIVE_SUFFIX)]

        # ZIP would not reduce disk use enough; store the PDF bytes unchanged.
        try:
            content.seek(0)
        except (AttributeError, OSError, ValueError):
            raise ValueError("Uploaded file stream could not be rewound after compression check.")
        return super()._save(name, content)

    def _open(self, name, mode="rb"):
        archive_name = self._archive_name(name)
        if mode not in {"rb", "r"} or not self._physical_exists(archive_name):
            return super()._open(name, mode)

        archive_path = self._physical_path(archive_name)
        archive = ZipFile(archive_path, mode="r")
        try:
            member = archive.open(_ARCHIVE_MEMBER, mode="r")
        except Exception:
            archive.close()
            raise
        return File(_ZipMemberReader(archive, member), name=name)

    def delete(self, name):
        # Use FileSystemStorage's physical path implementation directly: our
        # public path() intentionally refuses to expose a compressed file as if
        # it were the original payload.
        for physical_name in (name, self._archive_name(name)):
            try:
                os.remove(self._physical_path(physical_name))
            except FileNotFoundError:
                pass

    def size(self, name):
        archive_name = self._archive_name(name)
        if self._physical_exists(archive_name):
            with ZipFile(self._physical_path(archive_name), mode="r") as archive:
                return archive.getinfo(_ARCHIVE_MEMBER).file_size
        return super().size(name)

    def path(self, name):
        if self._physical_exists(self._archive_name(name)):
            raise NotImplementedError(
                "This private file is ZIP-compressed at rest. Use storage.open(name, 'rb') "
                "to read the original content instead of accessing a filesystem path."
            )
        return self._physical_path(name)

    def listdir(self, path):
        directories, files = super().listdir(path)
        logical_files = {name for name in files if not name.endswith(_ARCHIVE_SUFFIX)}
        logical_files.update(
            name[: -len(_ARCHIVE_SUFFIX)]
            for name in files
            if name.endswith(_ARCHIVE_SUFFIX)
        )
        return directories, sorted(logical_files)

    def get_accessed_time(self, name):
        archive_name = self._archive_name(name)
        if self._physical_exists(archive_name):
            return super().get_accessed_time(archive_name)
        return super().get_accessed_time(name)

    def get_created_time(self, name):
        archive_name = self._archive_name(name)
        if self._physical_exists(archive_name):
            return super().get_created_time(archive_name)
        return super().get_created_time(name)

    def get_modified_time(self, name):
        archive_name = self._archive_name(name)
        if self._physical_exists(archive_name):
            return super().get_modified_time(archive_name)
        return super().get_modified_time(name)
