from __future__ import annotations
from .managers import MANAGERS_GROUP_NAME
import logging
import mimetypes
import time
import hashlib
import uuid
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .lawyer_photo_import import (
    PHOTO_TTL_SECONDS,
    MAX_PHOTO_COUNT,
    MAX_PHOTOS_PER_CHUNK,
    _photo_path,
    _staging_directory,
    append_photo_batch,
    commit_photo_batch,
    delete_photo_batch,
    preview_photo_batch,
    stage_photo_batch,
    verify_photo_batch,
)

logger = logging.getLogger(__name__)

SESSION_KEY = "staff_lawyer_photo_batch"


def _require_main_admin(request) :
    user = request.user

    if not user.is_active :
        raise PermissionDenied("حساب کاربری فعال نیست.")

    if user.is_superuser :
        return

    if user.groups.filter(name = MANAGERS_GROUP_NAME).exists() :
        return

    raise PermissionDenied(
        "این بخش فقط برای مدیران مجاز است."
    )


def _get_batch(request) :
    batch = request.session.get(SESSION_KEY)

    if not isinstance(batch, dict) :
        return None

    if batch.get("owner_id") != request.user.pk :
        request.session.pop(SESSION_KEY, None)
        return None

    entries = batch.get("entries")

    if not isinstance(entries, list) or not entries :
        request.session.pop(SESSION_KEY, None)
        return None

    return batch


def _clear_batch(request, batch=None) :
    if batch :
        delete_photo_batch(
            batch.get("entries", []),
            request.user.pk,
        )

    request.session.pop(SESSION_KEY, None)
    request.session.modified = True


def _cleanup_expired_files(user_id) :
    directory = _staging_directory(user_id)
    cutoff = time.time() - PHOTO_TTL_SECONDS

    for path in directory.iterdir() :
        try :
            if path.is_symlink() :
                path.unlink(missing_ok = True)
                continue

            if path.is_file() and path.stat().st_mtime < cutoff :
                if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} :
                    path.unlink(missing_ok = True)

        except OSError :
            logger.exception("Expired lawyer photo cleanup failed")

def _uploaded_chunk_signature(uploads):
    chunk_digest = hashlib.sha256()

    for uploaded_file in uploads:
        file_digest = hashlib.sha256()

        uploaded_file.seek(0)

        try:
            for part in uploaded_file.chunks():
                file_digest.update(part)
        finally:
            uploaded_file.seek(0)

        chunk_digest.update(
            (uploaded_file.name or "").encode("utf-8", errors="replace")
        )
        chunk_digest.update(b"\0")

        chunk_digest.update(
            str(uploaded_file.size).encode("ascii")
        )
        chunk_digest.update(b"\0")

        chunk_digest.update(file_digest.digest())

    return chunk_digest.hexdigest()


@login_required
@require_http_methods(["POST"])
def staff_lawyer_photo_chunk_upload(request):
    user = request.user
    _require_main_admin(request)

    uploads = request.FILES.getlist("photos")

    if not uploads:
        return JsonResponse(
            {"ok": False, "error": "هیچ عکسی ارسال نشده است."},
            status=400,
        )

    if len(uploads) > MAX_PHOTOS_PER_CHUNK:
        return JsonResponse(
            {
                "ok": False,
                "error": f"هر بسته حداکثر {MAX_PHOTOS_PER_CHUNK} عکس می‌تواند داشته باشد.",
            },
            status=400,
        )

    try:
        upload_id = str(uuid.UUID(request.POST.get("upload_id", "")))
        chunk_index = int(request.POST.get("chunk_index", ""))
        total_chunks = int(request.POST.get("total_chunks", ""))
    except (ValueError, TypeError, AttributeError):
        return JsonResponse(
            {"ok": False, "error": "اطلاعات بسته ارسالی معتبر نیست."},
            status=400,
        )

    max_chunks = (
        MAX_PHOTO_COUNT + MAX_PHOTOS_PER_CHUNK - 1
    ) // MAX_PHOTOS_PER_CHUNK

    if not 1 <= total_chunks <= max_chunks:
        return JsonResponse(
            {"ok": False, "error": "تعداد بسته‌ها معتبر نیست."},
            status=400,
        )

    if not 0 <= chunk_index < total_chunks:
        return JsonResponse(
            {"ok": False, "error": "شماره بسته معتبر نیست."},
            status=400,
        )

    if chunk_index < total_chunks - 1:
        if len(uploads) != MAX_PHOTOS_PER_CHUNK:
            return JsonResponse(
                {
                    "ok": False,
                    "error": "تعداد عکس‌های بسته ناقص است.",
                },
                status=400,
            )

    signature = _uploaded_chunk_signature(uploads)

    current_batch = _get_batch(request)

    same_upload = (
        current_batch is not None
        and current_batch.get("upload_id") == upload_id
    )

    if same_upload:
        if current_batch.get("total_chunks") != total_chunks:
            return JsonResponse(
                {"ok": False, "error": "تعداد بسته‌های این آپلود تغییر کرده است."},
                status=409,
            )

        received_chunks = dict(
            current_batch.get("received_chunks") or {}
        )

        previous_signature = received_chunks.get(str(chunk_index))

        # جلوگیری از ثبت مجدد بسته در صورت تکرار درخواست شبکه
        if previous_signature is not None:
            if previous_signature != signature:
                return JsonResponse(
                    {
                        "ok": False,
                        "error": "این شماره بسته قبلاً با محتوای دیگری ثبت شده است.",
                    },
                    status=409,
                )

            return JsonResponse(
                {
                    "ok": True,
                    "duplicate": True,
                    "received_chunks": len(received_chunks),
                    "total_chunks": total_chunks,
                    "count": len(current_batch["entries"]),
                    "complete": len(received_chunks) == total_chunks,
                }
            )

        if chunk_index != len(received_chunks):
            return JsonResponse(
                {
                    "ok": False,
                    "error": "ترتیب ارسال بسته‌ها معتبر نیست.",
                },
                status=409,
            )

    elif chunk_index != 0:
        return JsonResponse(
            {
                "ok": False,
                "error": "ابتدا باید بسته اول ارسال شود.",
            },
            status=409,
        )

    new_entries = []

    try:
        new_entries = stage_photo_batch(uploads, user.pk)

        if same_upload:
            combined_entries = append_photo_batch(
                current_batch["entries"],
                new_entries,
                user.pk,
            )

            received_chunks = dict(
                current_batch.get("received_chunks") or {}
            )

        else:
            combined_entries = new_entries
            received_chunks = {}

        received_chunks[str(chunk_index)] = signature

    except ValidationError as exc:
        if new_entries:
            delete_photo_batch(new_entries, user.pk)

        return JsonResponse(
            {
                "ok": False,
                "error": " ".join(exc.messages),
            },
            status=400,
        )

    except Exception:
        if new_entries:
            delete_photo_batch(new_entries, user.pk)

        logger.exception(
            "Lawyer photo chunk upload failed for user_id=%s",
            user.pk,
        )

        return JsonResponse(
            {
                "ok": False,
                "error": "در پردازش بسته عکس‌ها خطای داخلی رخ داد.",
            },
            status=500,
        )

    new_batch = {
        "owner_id": user.pk,
        "entries": combined_entries,
        "upload_id": upload_id,
        "total_chunks": total_chunks,
        "received_chunks": received_chunks,
    }

    request.session[SESSION_KEY] = new_batch
    request.session.modified = True

    # حذف بسته قبلی فقط پس از موفقیت بسته جدید
    if not same_upload and current_batch:
        delete_photo_batch(
            current_batch.get("entries", []),
            user.pk,
        )

    return JsonResponse(
        {
            "ok": True,
            "duplicate": False,
            "received_chunks": len(received_chunks),
            "total_chunks": total_chunks,
            "count": len(combined_entries),
            "complete": len(received_chunks) == total_chunks,
        }
    )

@login_required(login_url = "accounts:staff_login")
@require_http_methods(["GET", "POST"])
def staff_lawyer_photo_management(request) :
    _require_main_admin(request)

    try :
        _cleanup_expired_files(request.user.pk)
    except (OSError, ValidationError) :
        logger.exception("Lawyer photo staging directory unavailable")
        messages.error(request, "فضای خصوصی تصاویر در دسترس نیست.")
        return redirect("accounts:staff_lawyers")

    if request.method == "POST" :
        uploads = request.FILES.getlist("photos")

        if not uploads :
            messages.error(request, "تصویری انتخاب نشده است.")
            return redirect("accounts:staff_lawyer_photos")

        try :
            entries = stage_photo_batch(
                uploads,
                request.user.pk,
            )

        except ValidationError as exc :
            messages.error(request, " ".join(exc.messages))
            return redirect("accounts:staff_lawyer_photos")

        except Exception :
            logger.exception(
                "Lawyer photo staging failed actor_id=%s",
                request.user.pk,
            )
            messages.error(request, "بارگذاری تصاویر ناموفق بود.")
            return redirect("accounts:staff_lawyer_photos")

        previous = _get_batch(request)

        # Store the new batch before deleting the previous one.
        request.session[SESSION_KEY] = {
            "owner_id" : request.user.pk,
            "entries" : entries,
        }
        request.session.modified = True

        if previous :
            delete_photo_batch(
                previous["entries"],
                request.user.pk,
            )

        messages.success(
            request,
            f"{len(entries)} تصویر با موفقیت بررسی و آماده پیش‌نمایش شد.",
        )

        return redirect("accounts:staff_lawyer_photos")

    batch = _get_batch(request)

    if not batch :
        return render(
            request,
            "accounts/staff_lawyer_photos.html",
            {"has_preview" : False},
        )

    try :
        rows = preview_photo_batch(
            batch["entries"],
            request.user.pk,
        )

    except ValidationError as exc :
        logger.warning(
            "Lawyer photo preview rejected actor_id=%s error=%s",
            request.user.pk,
            exc,
        )
        _clear_batch(request, batch)
        messages.error(request, " ".join(exc.messages))
        return redirect("accounts:staff_lawyer_photos")

    except OSError :
        logger.exception("Lawyer photo preview failed")
        _clear_batch(request, batch)
        messages.error(request, "خواندن تصاویر موقت ناموفق بود.")
        return redirect("accounts:staff_lawyer_photos")

    matched = [row for row in rows if row["status"] == "matched"]
    unmatched = [row for row in rows if row["status"] in {"not_found", "ambiguous"}]

    existing_photos = [
        row for row in matched
        if row["has_existing_photo"]
    ]

    for row in rows :
        row["preview_url"] = reverse(
            "accounts:staff_lawyer_photo_preview",
            kwargs = {"token" : row["token"]},
        )

    return render(
        request,
        "accounts/staff_lawyer_photos.html",
        {
            "has_preview" : True,
            "rows" : rows,
            "total_count" : len(rows),
            "matched_count" : len(matched),
            "unmatched_count" : len(unmatched),
            "existing_photo_count" : len(existing_photos),
            "new_photo_count" : len(matched) - len(existing_photos),
            "expires_in_minutes" : PHOTO_TTL_SECONDS // 60,
        },
    )


@login_required(login_url = "accounts:staff_login")
@require_http_methods(["GET"])
def staff_lawyer_photo_preview(request, token) :
    _require_main_admin(request)

    batch = _get_batch(request)

    if not batch :
        raise Http404("بسته تصاویر پیدا نشد.")

    entry = next(
        (
            item
            for item in batch["entries"]
            if item.get("token") == token
        ),
        None,
    )

    if entry is None :
        raise Http404("تصویر پیدا نشد.")

    try :
        verified = verify_photo_batch(
            [entry],
            request.user.pk,
        )
    except ValidationError :
        raise Http404("تصویر معتبر نیست.")

    path = verified[0][1]
    content_type = {
        ".png" : "image/png",
        ".webp" : "image/webp",
        ".jpg" : "image/jpeg",
        ".jpeg" : "image/jpeg",
    }.get(entry["suffix"], "application/octet-stream")
    response = FileResponse(
        path.open("rb"),
        content_type = content_type,
    )
    response["Content-Disposition"] = "inline"
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"

    return response


@login_required(login_url = "accounts:staff_login")
@require_http_methods(["POST"])
def staff_lawyer_photo_commit(request) :
    _require_main_admin(request)

    if request.POST.get("confirm_photos") != "1" :
        messages.error(request, "تأیید عملیات معتبر نیست.")
        return redirect("accounts:staff_lawyer_photos")

    batch = _get_batch(request)

    if not batch :
        messages.warning(request, "بسته معتبری برای ثبت وجود ندارد.")
        return redirect("accounts:staff_lawyer_photos")

    replace_existing = request.POST.get("replace_existing") == "1"
    skip_unmatched = request.POST.get("skip_unmatched") == "1"

    try :
        # Refresh database matching immediately before commit.
        rows = preview_photo_batch(
            batch["entries"],
            request.user.pk,
        )

        existing_count = sum(
            1
            for row in rows
            if row["status"] == "matched"
            and row["has_existing_photo"]
        )

        unmatched_count = sum(
            1 for row in rows
            if row["status"] in {"not_found", "ambiguous"}
        )

        if existing_count and not replace_existing :
            messages.error(
                request,
                "برای جایگزینی عکس‌های قبلی باید گزینه تأیید جایگزینی را فعال کنید.",
            )
            return redirect("accounts:staff_lawyer_photos")

        if unmatched_count and not skip_unmatched :
            messages.error(
                request,
                "برخی تصاویر پرونده متناظر ندارند؛ برای ادامه باید ردکردن آن‌ها را تأیید کنید.",
            )
            return redirect("accounts:staff_lawyer_photos")

        result = commit_photo_batch(
            batch["entries"],
            request.user.pk,
            replace_existing = replace_existing,
            skip_unmatched = skip_unmatched,
        )

    except ValidationError as exc :
        messages.error(request, " ".join(exc.messages))
        return redirect("accounts:staff_lawyer_photos")

    except Exception :
        logger.exception(
            "Lawyer photo commit failed actor_id=%s",
            request.user.pk,
        )
        messages.error(
            request,
            "ثبت تصاویر ناموفق بود. تغییرات دیتابیس بازگردانی شدند.",
        )
        return redirect("accounts:staff_lawyer_photos")

    _clear_batch(request, batch)

    messages.success(
        request,
        (
            f"ثبت تصاویر موفق بود. "
            f"عکس جدید: {result['new_photo_count']}، "
            f"عکس جایگزین‌شده: {result['replaced_count']}، "
            f"بدون پرونده متناظر: {result['unmatched_count']}"
        ),
    )

    return redirect("accounts:staff_lawyer_photos")


@login_required(login_url = "accounts:staff_login")
@require_http_methods(["POST"])
def staff_lawyer_photo_cancel(request) :
    _require_main_admin(request)

    batch = _get_batch(request)

    if batch :
        _clear_batch(request, batch)

    messages.info(request, "بسته تصاویر موقت حذف شد.")
    return redirect("accounts:staff_lawyer_photos")
