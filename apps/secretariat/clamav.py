"""Fail-closed ClamAV scanning for uploaded Secretariat attachments.

Files are copied to a private temporary quarantine file, streamed to clamd
using the documented INSTREAM protocol, then the quarantine copy is removed.
The caller must not persist the original upload until this function returns.
"""
from __future__ import annotations

import logging
import os
import socket
import struct
import tempfile
from pathlib import Path
from typing import BinaryIO

from django.conf import settings
from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

_DEFAULT_CHUNK_SIZE = 64 * 1024
_DEFAULT_STREAM_MAX = 24 * 1024 * 1024
_MAX_REPLY_BYTES = 8192


class ClamAVUnavailable(ValidationError):
    """The scanner is required but cannot provide a trustworthy result."""


class MalwareDetected(ValidationError):
    """ClamAV positively identified the uploaded content as malicious."""


def _clamav_enabled() -> bool:
    return bool(getattr(settings, "CLAMAV_ENABLED", False))


def _clamav_required() -> bool:
    # Production should never silently accept unscanned uploads. Development
    # may opt out explicitly while the local ClamAV service is not running.
    debug = bool(getattr(settings, "DEBUG", True))
    return bool(getattr(settings, "CLAMAV_REQUIRED", not debug))


def _clamav_endpoint() -> tuple[str, int, float, float]:
    host = str(getattr(settings, "CLAMAV_HOST", "127.0.0.1") or "").strip()
    try:
        port = int(getattr(settings, "CLAMAV_PORT", 3310))
        connect_timeout = float(getattr(settings, "CLAMAV_CONNECT_TIMEOUT", 3.0))
        read_timeout = float(getattr(settings, "CLAMAV_READ_TIMEOUT", 120.0))
    except (TypeError, ValueError) as exc:
        raise ClamAVUnavailable("تنظیمات اتصال به ضدویروس معتبر نیست.") from exc

    if not host or not 1 <= port <= 65535:
        raise ClamAVUnavailable("نشانی سرویس ضدویروس معتبر نیست.")
    if not 0 < connect_timeout <= 30 or not 0 < read_timeout <= 600:
        raise ClamAVUnavailable("مهلت اتصال یا اسکن ضدویروس خارج از محدوده مجاز است.")
    return host, port, connect_timeout, read_timeout


def _read_reply(sock: socket.socket) -> str:
    reply = bytearray()
    while b"\0" not in reply:
        chunk = sock.recv(1024)
        if not chunk:
            break
        reply.extend(chunk)
        if len(reply) > _MAX_REPLY_BYTES:
            raise ClamAVUnavailable("پاسخ سرویس ضدویروس بیش از حد مجاز است.")

    if b"\0" not in reply:
        raise ClamAVUnavailable("پاسخ سرویس ضدویروس ناقص است.")
    raw = bytes(reply).split(b"\0", 1)[0]
    try:
        return raw.decode("utf-8", "strict").strip()
    except UnicodeDecodeError as exc:
        raise ClamAVUnavailable("پاسخ سرویس ضدویروس قابل خواندن نیست.") from exc


def ping_clamav() -> str:
    """Verify clamd is reachable and speaks the expected framed protocol."""
    if not _clamav_enabled():
        raise ClamAVUnavailable("اتصال به ضدویروس در تنظیمات برنامه فعال نشده است.")

    host, port, connect_timeout, read_timeout = _clamav_endpoint()
    try:
        with socket.create_connection((host, port), timeout=connect_timeout) as sock:
            sock.settimeout(read_timeout)
            sock.sendall(b"zPING\0")
            reply = _read_reply(sock)
    except ClamAVUnavailable:
        raise
    except (OSError, TimeoutError, socket.timeout) as exc:
        logger.exception("ClamAV ping failed")
        raise ClamAVUnavailable(
            "سرویس ضدویروس در دسترس نیست؛ بارگذاری فایل تا برقراری ارتباط متوقف شده است."
        ) from exc

    if reply != "PONG":
        raise ClamAVUnavailable("پاسخ سرویس ضدویروس برای آزمون اتصال معتبر نیست.")
    return reply


# HMB_PRIVATE_UPLOAD_QUARANTINE_ROOT_V1
def _quarantine_directory() -> Path:
    """Return a validated quarantine directory under the private storage root.

    Use the same storage class as persistent private files so its path policy
    (outside BASE_DIR and MEDIA_ROOT) is the single source of truth.
    """
    from django.core.exceptions import ImproperlyConfigured
    from .private_storage import PrivateOnlineRequestStorage

    try:
        private_root = Path(PrivateOnlineRequestStorage().location).expanduser().resolve()
    except ImproperlyConfigured as exc:
        raise ClamAVUnavailable(
            "مخزن خصوصی فایل‌ها به‌درستی پیکربندی نشده است؛ بارگذاری متوقف شد."
        ) from exc

    configured_quarantine = getattr(settings, "UPLOAD_QUARANTINE_ROOT", None)
    raw_root = Path(configured_quarantine or (private_root / ".quarantine")).expanduser()
    if raw_root.is_symlink():
        raise ClamAVUnavailable("مسیر قرنطینه نمی‌تواند پیوند نمادین باشد.")
    root = raw_root.resolve()

    project_root = Path(getattr(settings, "BASE_DIR", Path.cwd())).expanduser().resolve()
    if (
        root == project_root
        or root.is_relative_to(project_root)
        or project_root.is_relative_to(root)
    ):
        raise ClamAVUnavailable(
            "مسیر قرنطینه باید یک پوشه اختصاصی خارج از مسیر پروژه باشد."
        )

    media_root_value = getattr(settings, "MEDIA_ROOT", None)
    if media_root_value:
        media_root = Path(media_root_value).expanduser().resolve()
        if (
            root == media_root
            or root.is_relative_to(media_root)
            or media_root.is_relative_to(root)
        ):
            raise ClamAVUnavailable(
                "مسیر قرنطینه باید خارج از مسیر عمومی فایل‌های رسانه‌ای باشد."
            )

    if root == Path(root.anchor):
        raise ClamAVUnavailable("مسیر قرنطینه نمی‌تواند ریشه فایل‌سیستم باشد.")

    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or not root.is_dir():
            raise OSError("quarantine path is not a regular directory")
        # POSIX mode is best-effort only on Windows. The deployment must also
        # set a restrictive NTFS DACL for the actual Django service identity.
        os.chmod(root, 0o700)
    except OSError as exc:
        logger.exception("Unable to prepare private upload quarantine")
        raise ClamAVUnavailable(
            "فضای قرنطینه امن برای بررسی فایل قابل آماده‌سازی نیست."
        ) from exc
    return root


def _copy_to_quarantine(uploaded_file, quarantine_file: BinaryIO, *, expected_size: int, chunk_size: int) -> int:
    copied = 0
    try:
        uploaded_file.seek(0)
        for chunk in uploaded_file.chunks(chunk_size=chunk_size):
            if not chunk:
                continue
            copied += len(chunk)
            if copied > expected_size:
                raise ValidationError("اندازه فایل هنگام انتقال به قرنطینه تغییر کرده است.")
            quarantine_file.write(chunk)
    except ValidationError:
        raise
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        raise ClamAVUnavailable("خواندن فایل برای اسکن امنیتی ممکن نیست.") from exc
    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass

    if copied != expected_size:
        raise ValidationError("اندازه فایل هنگام انتقال به قرنطینه با اندازه اعتبارسنجی‌شده یکسان نیست.")
    quarantine_file.flush()
    quarantine_file.seek(0)
    return copied


def _send_instream(quarantine_file: BinaryIO, *, expected_size: int, chunk_size: int) -> str:
    host, port, connect_timeout, read_timeout = _clamav_endpoint()
    sent = 0
    try:
        with socket.create_connection((host, port), timeout=connect_timeout) as sock:
            sock.settimeout(read_timeout)
            # NUL-framed INSTREAM command; each chunk uses a 4-byte network-order length.
            sock.sendall(b"zINSTREAM\0")
            while True:
                chunk = quarantine_file.read(chunk_size)
                if not chunk:
                    break
                sent += len(chunk)
                if sent > expected_size:
                    raise ClamAVUnavailable("اندازه فایل قرنطینه‌شده از مقدار مورد انتظار بیشتر است.")
                sock.sendall(struct.pack("!I", len(chunk)))
                sock.sendall(chunk)
            if sent != expected_size:
                raise ClamAVUnavailable("اندازه فایل ارسالی به ضدویروس کامل نیست.")
            sock.sendall(struct.pack("!I", 0))
            return _read_reply(sock)
    except ClamAVUnavailable:
        raise
    except (OSError, TimeoutError, socket.timeout, struct.error) as exc:
        logger.exception("ClamAV INSTREAM scan failed")
        raise ClamAVUnavailable(
            "سرویس ضدویروس در دسترس نیست یا اسکن کامل نشد؛ فایل ذخیره نشد."
        ) from exc


def _interpret_scan_reply(reply: str, *, original_name: str) -> None:
    normalized = (reply or "").strip()
    if normalized.endswith(": OK") or normalized == "OK":
        return
    if normalized.endswith(" FOUND"):
        # Do not expose signature names or scanner internals to the submitting user.
        logger.warning("ClamAV detected malware in an uploaded attachment")
        raise MalwareDetected(
            f"فایل «{original_name}» توسط ضدویروس آلوده تشخیص داده شد و پذیرفته نشد."
        )
    if normalized.endswith(" ERROR") or " ERROR" in normalized:
        logger.error("ClamAV returned an error response: %s", normalized[:300])
        raise ClamAVUnavailable(
            "ضدویروس نتوانست فایل را کامل بررسی کند؛ فایل ذخیره نشد."
        )
    logger.error("Unexpected ClamAV response: %s", normalized[:300])
    raise ClamAVUnavailable("پاسخ ضدویروس قابل اطمینان نیست؛ فایل ذخیره نشد.")


def scan_uploaded_file(uploaded_file, *, expected_size: int, original_name: str) -> dict:
    """Quarantine, scan, and clean up an uploaded file before final persistence.

    The function is deliberately fail-closed whenever ClamAV is enabled. If
    CLAMAV_REQUIRED is true while CLAMAV_ENABLED is false, uploads are rejected
    rather than silently skipping antivirus inspection.
    """
    if not _clamav_enabled():
        if _clamav_required():
            raise ClamAVUnavailable(
                "اسکن ضدویروس برای بارگذاری فایل الزامی است اما در تنظیمات فعال نشده است."
            )
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass
        return {"status": "skipped", "bytes_scanned": 0}

    try:
        expected_size = int(expected_size)
        chunk_size = int(getattr(settings, "CLAMAV_STREAM_CHUNK_SIZE", _DEFAULT_CHUNK_SIZE))
        stream_limit = int(getattr(settings, "CLAMAV_STREAM_MAX_LENGTH", _DEFAULT_STREAM_MAX))
    except (TypeError, ValueError) as exc:
        raise ClamAVUnavailable("تنظیمات محدودیت اسکن ضدویروس معتبر نیست.") from exc

    try:
        if expected_size <= 0 or expected_size > stream_limit:
            raise ClamAVUnavailable("اندازه فایل از محدودیت جریان اسکن ضدویروس بیشتر است.")
        if chunk_size < 4096 or chunk_size > 1024 * 1024:
            raise ClamAVUnavailable("اندازه قطعه‌های ارسالی به ضدویروس معتبر نیست.")

        quarantine_root = _quarantine_directory()
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            prefix="upload-",
            suffix=".quarantine",
            dir=str(quarantine_root),
            delete=True,
        ) as quarantined:
            _copy_to_quarantine(
                uploaded_file,
                quarantined,
                expected_size=expected_size,
                chunk_size=chunk_size,
            )
            reply = _send_instream(
                quarantined,
                expected_size=expected_size,
                chunk_size=chunk_size,
            )
            _interpret_scan_reply(reply, original_name=original_name)
    except (ClamAVUnavailable, MalwareDetected, ValidationError):
        raise
    except OSError as exc:
        logger.exception("Quarantine file could not be created or removed")
        raise ClamAVUnavailable(
            "مدیریت فایل موقت قرنطینه ناموفق بود؛ فایل ذخیره نشد."
        ) from exc
    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass

    return {"status": "clean", "bytes_scanned": expected_size}
