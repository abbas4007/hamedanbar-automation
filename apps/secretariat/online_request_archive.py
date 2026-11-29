from __future__ import annotations

import tempfile
import zipfile


class EmptyArchiveError(Exception):
    """Raised when an online request has no downloadable attachments."""


class ArchiveSizeLimitError(Exception):
    """Raised when the combined attachment bytes exceed the configured limit."""


_CHUNK_SIZE = 1024 * 1024
_SPOOL_MEMORY_LIMIT = 8 * 1024 * 1024


def _archive_member_name(original_name: str, used: set[str]) -> str:
    """Return a flat, safe, unique name; never preserve user-supplied paths."""
    value = str(original_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    value = "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    value = value.replace("\x00", "").strip(" .")[:220]
    if not value or value in {".", ".."}:
        value = "attachment"

    candidate = value
    dot = value.rfind(".")
    if dot > 0:
        stem, suffix = value[:dot], value[dot:]
    else:
        stem, suffix = value, ""
    counter = 2
    while candidate in used:
        candidate = f"{stem} ({counter}){suffix}"
        counter += 1
    used.add(candidate)
    return candidate


def create_online_request_archive(attachments, *, max_total_size: int):
    """Create a private, spooled ZIP archive from already-authorized attachments.

    Files are read in chunks and written to a SpooledTemporaryFile, so large
    archives spill to disk rather than being retained entirely in RAM.
    The caller owns and must close the returned file object.
    """
    items = list(attachments)
    if not items:
        raise EmptyArchiveError("این درخواست پیوست قابل دانلود ندارد.")

    try:
        limit = int(max_total_size)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_total_size must be a positive integer") from exc
    if limit <= 0:
        raise ValueError("max_total_size must be a positive integer")

    declared_total = sum(max(0, int(getattr(item, "size", 0) or 0)) for item in items)
    if declared_total > limit:
        raise ArchiveSizeLimitError("حجم مجموع پیوست‌ها از سقف مجاز دانلود یکجا بیشتر است.")

    output = tempfile.SpooledTemporaryFile(max_size=_SPOOL_MEMORY_LIMIT, mode="w+b")
    actual_total = 0
    used_names: set[str] = set()

    try:
        with zipfile.ZipFile(
            output,
            mode="w",
            compression=zipfile.ZIP_STORED,
            allowZip64=True,
        ) as archive:
            for attachment in items:
                source = attachment.file.open("rb")
                try:
                    member_name = _archive_member_name(attachment.original_name, used_names)
                    info = zipfile.ZipInfo(member_name)
                    info.compress_type = zipfile.ZIP_STORED
                    info.external_attr = 0o600 << 16

                    with archive.open(info, mode="w") as destination:
                        while True:
                            chunk = source.read(_CHUNK_SIZE)
                            if not chunk:
                                break
                            actual_total += len(chunk)
                            if actual_total > limit:
                                raise ArchiveSizeLimitError(
                                    "حجم واقعی پیوست‌ها از سقف مجاز دانلود یکجا بیشتر است."
                                )
                            destination.write(chunk)
                finally:
                    source.close()

        output.seek(0)
        return output, len(items), actual_total
    except Exception:
        output.close()
        raise
