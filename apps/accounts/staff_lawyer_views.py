from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import uuid
from .managers import MANAGERS_GROUP_NAME
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import CommandError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.secretariat.file_validation import validate_uploaded_attachment

from .management.commands.import_lawyers import Command as ImportLawyersCommand


logger = logging.getLogger(__name__)

SESSION_KEY = "staff_lawyer_import_pending"
PENDING_TTL_SECONDS = 30 * 60
PREVIEW_LIMIT = 100
CHUNK_SIZE = 64 * 1024
DEFAULT_MAX_UPLOAD_SIZE = 24 * 1024 * 1024
MEMBER_TYPE_LABELS = {"lawyer": "وکیل", "trainee": "کارآموز"}


def _require_main_admin(request):
    user = request.user

    if not user.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")

    if user.is_superuser:
        return

    if user.groups.filter(name=MANAGERS_GROUP_NAME).exists():
        return

    raise PermissionDenied(
        "این بخش فقط برای مدیران مجاز است."
    )


def _staging_directory():
    """
    Return a private staging directory outside publicly served MEDIA_ROOT.
    """
    root_value = getattr(
        settings,
        "UPLOAD_QUARANTINE_ROOT",
        Path(settings.BASE_DIR) / "private_quarantine",
    )

    root = Path(root_value).expanduser().resolve()

    media_root_value = getattr(settings, "MEDIA_ROOT", None)

    if media_root_value:
        media_root = Path(media_root_value).expanduser().resolve()

        if root == media_root or root.is_relative_to(media_root):
            raise ValidationError(
                "مسیر نگهداری فایل واردسازی باید خارج از MEDIA_ROOT باشد."
            )

    root.mkdir(mode=0o700, parents=True, exist_ok=True)

    directory = root / "lawyer-imports"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    resolved_directory = directory.resolve()

    if not resolved_directory.is_relative_to(root):
        raise ValidationError("مسیر موقت فایل واردسازی معتبر نیست.")

    if resolved_directory.is_symlink():
        raise ValidationError("مسیر موقت فایل نباید پیوند نمادین باشد.")

    # On Windows, configure an NTFS ACL for the application identity.
    os.chmod(directory, 0o700)

    return directory


def _file_path(token):
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        return None

    return _staging_directory() / f"{token}.xlsx"


def _delete_pending_file(token):
    path = _file_path(token)

    if path is None:
        return

    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.exception("Could not delete staged lawyer import file")


def _cleanup_expired_files():
    """
    Remove staged files older than the allowed preview lifetime.
    """
    directory = _staging_directory()
    cutoff = time.time() - PENDING_TTL_SECONDS

    for path in directory.glob("*.xlsx"):
        try:
            if path.is_symlink():
                path.unlink(missing_ok=True)
                continue

            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not clean expired lawyer import file")


def _sha256_file(path):
    digest = hashlib.sha256()
    total_size = 0

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK_SIZE), b""):
            total_size += len(chunk)
            digest.update(chunk)

    return total_size, digest.hexdigest()


def _reject_macro_enabled_xlsx(uploaded_file):
    """
    Reject macro-enabled Office content even when renamed to .xlsx.
    """
    uploaded_file.seek(0)

    try:
        with ZipFile(uploaded_file) as archive:
            names = {name.lower() for name in archive.namelist()}

            forbidden_names = (
                "xl/vbaproject.bin",
            )

            if any(
                name.endswith(forbidden)
                for name in names
                for forbidden in forbidden_names
            ):
                raise ValidationError(
                    "فایل‌های Excel دارای ماکرو پذیرفته نمی‌شوند."
                )

            if any(
                name.startswith("xl/macrosheets/")
                or name.startswith("xl/intlmacrosheets/")
                for name in names
            ):
                raise ValidationError(
                    "فایل‌های Excel دارای ماکرو پذیرفته نمی‌شوند."
                )

            content_types = archive.read("[Content_Types].xml").lower()

            if b"macroenabled" in content_types or b"vbaproject" in content_types:
                raise ValidationError(
                    "محتوای ماکرو در فایل Excel مجاز نیست."
                )

    except (BadZipFile, KeyError, OSError) as exc:
        raise ValidationError(
            "ساختار داخلی فایل Excel معتبر نیست."
        ) from exc

    finally:
        uploaded_file.seek(0)


def _store_uploaded_file(uploaded_file, user, *, member_type="lawyer"):
    if member_type not in MEMBER_TYPE_LABELS:
        raise ValidationError("نوع عضو برای واردسازی معتبر نیست.")
    original_name = str(getattr(uploaded_file, "name", "") or "")

    if Path(original_name).suffix.lower() != ".xlsx":
        raise ValidationError(
            "فقط فایل Excel با پسوند .xlsx پذیرفته می‌شود."
        )

    configured_limit = int(
        getattr(
            settings,
            "LAWYER_IMPORT_MAX_FILE_SIZE",
            DEFAULT_MAX_UPLOAD_SIZE,
        )
    )

    antivirus_limit = int(
        getattr(
            settings,
            "CLAMAV_STREAM_MAX_LENGTH",
            DEFAULT_MAX_UPLOAD_SIZE,
        )
    )

    max_size = min(configured_limit, antivirus_limit)

    if max_size <= 0:
        raise ValidationError("محدودیت حجم فایل معتبر نیست.")

    # Structural validation, bounded size, SHA-256 and antivirus inspection.
    metadata = validate_uploaded_attachment(
        uploaded_file,
        max_size=max_size,
        calculate_sha256=True,
    )

    _reject_macro_enabled_xlsx(uploaded_file)

    directory = _staging_directory()
    token = uuid.uuid4().hex
    destination = directory / f"{token}.xlsx"

    fd = os.open(
        str(destination),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    copied_size = 0
    copied_digest = hashlib.sha256()

    try:
        uploaded_file.seek(0)

        with os.fdopen(fd, "wb") as target:
            for chunk in uploaded_file.chunks(CHUNK_SIZE):
                copied_size += len(chunk)

                if copied_size > max_size:
                    raise ValidationError(
                        "حجم فایل هنگام ذخیره از حد مجاز بیشتر شد."
                    )

                copied_digest.update(chunk)
                target.write(chunk)

            target.flush()
            os.fsync(target.fileno())

        if copied_size != metadata["size"]:
            raise ValidationError(
                "اندازه فایل پس از اعتبارسنجی تغییر کرده است."
            )

        if copied_digest.hexdigest() != metadata["sha256"]:
            raise ValidationError(
                "محتوای فایل پس از اعتبارسنجی تغییر کرده است."
            )

    except Exception:
        destination.unlink(missing_ok=True)
        raise

    return {
        "token": token,
        "owner_id": user.pk,
        "member_type": member_type,
        "created_at": int(time.time()),
        "original_name": metadata["original_name"],
        "size": copied_size,
        "sha256": copied_digest.hexdigest(),
    }


def _get_pending_file(request):
    pending = request.session.get(SESSION_KEY)

    if not isinstance(pending, dict):
        return None

    # Older staged sessions without a type are treated as lawyer imports.
    member_type = pending.get("member_type", "lawyer")
    if member_type not in MEMBER_TYPE_LABELS:
        _delete_pending_file(pending.get("token"))
        request.session.pop(SESSION_KEY, None)
        request.session.modified = True
        return None
    if "member_type" not in pending:
        pending["member_type"] = member_type
        request.session[SESSION_KEY] = pending
        request.session.modified = True

    if pending.get("owner_id") != request.user.pk:
        request.session.pop(SESSION_KEY, None)
        return None

    token = pending.get("token")
    created_at = pending.get("created_at")

    try:
        created_at = int(created_at)
    except (TypeError, ValueError):
        request.session.pop(SESSION_KEY, None)
        return None

    if time.time() - created_at > PENDING_TTL_SECONDS:
        _delete_pending_file(token)
        request.session.pop(SESSION_KEY, None)

        messages.warning(
            request,
            "مهلت پیش‌نمایش فایل به پایان رسیده است. لطفاً فایل را دوباره بارگذاری کنید.",
        )
        return None

    path = _file_path(token)

    if path is None or not path.is_file() or path.is_symlink():
        request.session.pop(SESSION_KEY, None)
        return None

    try:
        size, digest = _sha256_file(path)
    except OSError:
        request.session.pop(SESSION_KEY, None)
        return None

    if size != pending.get("size") or digest != pending.get("sha256"):
        _delete_pending_file(token)
        request.session.pop(SESSION_KEY, None)

        messages.error(
            request,
            "محتوای فایل موقت تغییر کرده است. لطفاً فایل را مجدداً بارگذاری کنید.",
        )
        return None

    return pending, path


@login_required(login_url="accounts:staff_login")
@require_http_methods(["GET", "POST"])
def staff_lawyer_management(request):
    _require_main_admin(request)

    try:
        _cleanup_expired_files()
    except (OSError, ValidationError):
        logger.exception("Lawyer import staging directory is unavailable")
        messages.error(
            request,
            "فضای خصوصی نگهداری فایل واردسازی در دسترس نیست.",
        )
        return render(
            request,
            "accounts/staff_lawyer_management.html",
            {"has_preview": False, "selected_member_type": "lawyer"},
        )

    if request.method == "POST":
        uploaded_file = request.FILES.get("excel_file")

        if uploaded_file is None:
            messages.error(request, "ابتدا فایل Excel را انتخاب کنید.")
            return redirect("accounts:staff_lawyers")

        member_type = (request.POST.get("member_type") or "lawyer").strip()
        if member_type not in MEMBER_TYPE_LABELS:
            messages.error(request, "نوع عضو انتخاب‌شده معتبر نیست.")
            return redirect("accounts:staff_lawyers")

        try:
            new_pending = _store_uploaded_file(
                uploaded_file,
                request.user,
                member_type=member_type,
            )

        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("accounts:staff_lawyers")

        except Exception:
            logger.exception(
                "Lawyer Excel upload failed actor_id=%s",
                request.user.pk,
            )
            messages.error(
                request,
                "بارگذاری یا اعتبارسنجی فایل ناموفق بود.",
            )
            return redirect("accounts:staff_lawyers")

        previous = request.session.get(SESSION_KEY)

        if isinstance(previous, dict):
            _delete_pending_file(previous.get("token"))

        request.session[SESSION_KEY] = new_pending
        request.session.modified = True

        logger.info(
            "Lawyer Excel uploaded actor_id=%s token=%s size=%s",
            request.user.pk,
            new_pending["token"],
            new_pending["size"],
        )

        messages.success(
            request,
            "فایل با موفقیت بررسی و برای پیش‌نمایش آماده شد.",
        )

        return redirect("accounts:staff_lawyers")

    pending_result = _get_pending_file(request)

    if not pending_result:
        return render(
            request,
            "accounts/staff_lawyer_management.html",
            {"has_preview": False, "selected_member_type": "lawyer"},
        )

    pending, path = pending_result

    try:
        command = ImportLawyersCommand()
        preview = command.prepare_import(
            path,
            member_type=pending["member_type"],
        )

    except (CommandError, ValidationError, OSError, ValueError) as exc:
        logger.warning(
            "Lawyer Excel preview rejected actor_id=%s token=%s error=%s",
            request.user.pk,
            pending["token"],
            exc,
        )

        _delete_pending_file(pending["token"])
        request.session.pop(SESSION_KEY, None)

        messages.error(
            request,
            f"ساخت پیش‌نمایش ناموفق بود: {exc}",
        )

        return redirect("accounts:staff_lawyers")

    issues = preview["issues"]
    valid_records = preview["valid_records"]

    invalid_row_numbers = preview["invalid_row_numbers"]

    context = {
        "has_preview": True,
        "original_name": pending["original_name"],
        "selected_member_type": pending["member_type"],
        "member_type_label": MEMBER_TYPE_LABELS[pending["member_type"]],
        "file_size": pending["size"],
        "expires_in_minutes": PENDING_TTL_SECONDS // 60,
        "total_rows": preview["non_empty_rows"],
        "valid_count": len(valid_records),
        "invalid_count": len(invalid_row_numbers),
        "issue_count": len(issues),
        "records": valid_records[:PREVIEW_LIMIT],
        "issues": issues[:PREVIEW_LIMIT],
        "records_truncated": len(valid_records) > PREVIEW_LIMIT,
        "issues_truncated": len(issues) > PREVIEW_LIMIT,
        "preview_limit": PREVIEW_LIMIT,
    }

    return render(
        request,
        "accounts/staff_lawyer_management.html",
        context,
    )

@login_required(login_url="accounts:staff_login")
@require_http_methods(["POST"])
def staff_lawyer_import_commit(request):
    _require_main_admin(request)

    if request.POST.get("confirm_import") != "1":
        messages.error(request, "تأیید ثبت معتبر نیست.")
        return redirect("accounts:staff_lawyers")

    try:
        pending_result = _get_pending_file(request)
    except (OSError, ValidationError):
        logger.exception(
            "Unable to access pending lawyer import actor_id=%s",
            request.user.pk,
        )
        messages.error(request, "دسترسی به فایل موقت امکان‌پذیر نیست.")
        return redirect("accounts:staff_lawyers")

    if not pending_result:
        messages.warning(
            request,
            "فایل معتبری برای ثبت وجود ندارد. لطفاً دوباره بارگذاری کنید.",
        )
        return redirect("accounts:staff_lawyers")

    pending, path = pending_result

    try:
        # Always rebuild the preview immediately before committing.
        command = ImportLawyersCommand()
        preview = command.prepare_import(
            path,
            member_type=pending["member_type"],
        )

        if preview["issues"]:
            messages.error(
                request,
                f"ثبت انجام نشد؛ {len(preview['issues'])} مورد خطا "
                "در اعتبارسنجی مجدد پیدا شد. اطلاعات را اصلاح کنید.",
            )
            return redirect("accounts:staff_lawyers")

        if not preview["valid_records"]:
            messages.warning(
                request,
                "ردیف سالمی برای ثبت وجود ندارد.",
            )
            return redirect("accounts:staff_lawyers")

        result = command.commit_import(
            preview,
            skip_invalid=False,
        )

        if not result["committed"]:
            messages.warning(request, "عملیات واردسازی انجام نشد.")
            return redirect("accounts:staff_lawyers")

    except (CommandError, ValidationError, OSError, ValueError) as exc:
        logger.warning(
            "Lawyer import commit rejected actor_id=%s token=%s error=%s",
            request.user.pk,
            pending["token"],
            exc,
        )
        messages.error(request, f"ثبت اطلاعات انجام نشد: {exc}")
        return redirect("accounts:staff_lawyers")

    except Exception:
        logger.exception(
            "Unexpected lawyer import commit failure actor_id=%s token=%s",
            request.user.pk,
            pending["token"],
        )
        messages.error(
            request,
            "خطای غیرمنتظره رخ داد؛ تغییرات پایگاه داده بازگردانی شدند.",
        )
        return redirect("accounts:staff_lawyers")

    # Invalidate the session before deleting the staged file.
    request.session.pop(SESSION_KEY, None)
    request.session.modified = True

    _delete_pending_file(pending["token"])

    logger.info(
        "Lawyer import committed actor_id=%s created_users=%s reused_users=%s "
        "created_profiles=%s completed_profiles=%s",
        request.user.pk,
        result["created_users"],
        result["reused_users"],
        result["created_profiles"],
        result["completed_profiles"],
    )

    messages.success(
        request,
        (
            "واردسازی با موفقیت انجام شد. "
            f"حساب جدید: {result['created_users']} | "
            f"حساب موجود: {result['reused_users']} | "
            f"پرونده جدید: {result['created_profiles']} | "
            f"پرونده تکمیل‌شده: {result['completed_profiles']}"
        ),
    )

    return redirect("accounts:staff_lawyers")