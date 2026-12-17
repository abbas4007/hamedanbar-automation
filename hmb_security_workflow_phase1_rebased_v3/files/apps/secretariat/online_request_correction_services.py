from __future__ import annotations

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.members.notification_services import notify_online_request_status
from apps.members.online_request_forms import SIGNATURE_ATTACHMENT_NAME

from .file_validation import validate_uploaded_attachment
from .models import OnlineRequest, OnlineRequestAttachment, OnlineRequestEvent
from .online_request_services import (
    _record_event,
    _require_secretariat_assignment,
)


@transaction.atomic
def return_online_request_for_correction(
    *,
    request_id,
    actor,
    reason,
    request=None,
):
    """Return an in-review request to its owner without rejecting or closing it."""

    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association")
        .get(pk=request_id)
    )

    # Only the currently assigned receptionist can return the request.
    _require_secretariat_assignment(
        actor=actor,
        association_id=online_request.association_id,
        online_request=online_request,
    )

    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        raise ValidationError(
            "فقط درخواستِ در حال بررسی را می‌توان برای رفع نقص بازگرداند."
        )

    reason = (reason or "").strip()

    if len(reason) < 10:
        raise ValidationError({
            "reason": "توضیح رفع نقص باید حداقل ۱۰ نویسه باشد."
        })

    if len(reason) > 500:
        raise ValidationError({
            "reason": "توضیح رفع نقص نمی‌تواند بیشتر از ۵۰۰ نویسه باشد."
        })

    online_request.status = OnlineRequest.Status.RETURNED
    online_request.decision_note = reason
    online_request.reviewed_by = actor
    online_request.reviewed_at = timezone.now()

    online_request.save(
        update_fields=(
            "status",
            "decision_note",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        )
    )

    return_event = _record_event(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.RETURNED,
        actor=actor,
        description=reason,
        request=request,
    )

    notify_online_request_status(online_request, event=return_event)

    from .online_request_returned_sms_services import ensure_online_request_returned_sms_outbox

    ensure_online_request_returned_sms_outbox(
        online_request=online_request,
        event=return_event,
    )


    return online_request


@transaction.atomic
def submit_online_request_correction(
    *,
    request_id,
    member_profile,
    actor,
    response_text,
    files=(),
    request=None,
):
    """Append a lawyer's correction response and optional files to a returned request."""

    if (
        actor is None
        or not actor.is_active
        or member_profile is None
        or member_profile.user_id != actor.pk
        or not actor.groups.filter(name="Members").exists()
    ):
        raise PermissionDenied(
            "فقط صاحب درخواست با حساب فعال وکیل می‌تواند پاسخ رفع نقص ارسال کند."
        )

    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association")
        .get(pk=request_id)
    )

    if online_request.member_profile_id != member_profile.pk:
        raise PermissionDenied("این درخواست متعلق به شما نیست.")

    if online_request.status != OnlineRequest.Status.RETURNED:
        raise ValidationError(
            "این درخواست در انتظار رفع نقص نیست یا قبلاً پاسخ آن ارسال شده است."
        )

    response_text = (response_text or "").strip()

    if len(response_text) < 5:
        raise ValidationError({
            "response": "توضیح پاسخ رفع نقص باید حداقل ۵ نویسه باشد."
        })

    if len(response_text) > 500:
        raise ValidationError({
            "response": "توضیح پاسخ نمی‌تواند بیشتر از ۵۰۰ نویسه باشد."
        })

    files = list(files or [])

    max_files = int(
        getattr(settings, "ONLINE_REQUEST_MAX_ATTACHMENTS", 5)
    )
    max_total_size = int(
        getattr(
            settings,
            "ONLINE_REQUEST_MAX_TOTAL_SIZE",
            30 * 1024 * 1024,
        )
    )
    max_file_size = int(
        getattr(
            settings,
            "ONLINE_REQUEST_MAX_ATTACHMENT_SIZE",
            10 * 1024 * 1024,
        )
    )

    existing_attachments = list(online_request.attachments.all())

    if len(existing_attachments) + len(files) > max_files:
        raise ValidationError(
            f"هر درخواست حداکثر می‌تواند {max_files} پیوست داشته باشد."
        )

    total_size = sum(
        int(item.size or 0) for item in existing_attachments
    )

    prepared_files = []

    for uploaded in files:
        metadata = validate_uploaded_attachment(
            uploaded,
            max_size=max_file_size,
            calculate_sha256=True,
        )

        original_name = metadata["original_name"]

        if (
            original_name == SIGNATURE_ATTACHMENT_NAME
            or original_name.startswith("__lawyer_signature__")
        ):
            raise ValidationError(
                "نام این فایل برای امضای سیستمی رزرو شده است."
            )

        total_size += metadata["size"]

        if total_size > max_total_size:
            raise ValidationError(
                "حجم مجموع فایل‌های درخواست از حد مجاز بیشتر می‌شود."
            )

        prepared_files.append((uploaded, metadata))

    saved_attachments = []
    pending_attachment = None

    try:
        for uploaded, metadata in prepared_files:
            attachment = OnlineRequestAttachment(
                online_request=online_request,
                file=uploaded,
                original_name=metadata["original_name"],
                content_type=metadata["content_type"],
                size=metadata["size"],
                sha256=metadata["sha256"],
            )

            attachment.full_clean()
            pending_attachment = attachment
            attachment.save()

            saved_attachments.append(attachment)
            pending_attachment = None

        # The original request body and attachments remain immutable.
        # The lawyer's correction is recorded as a separate event.
        online_request.status = OnlineRequest.Status.SUBMITTED
        online_request.reviewed_by = None
        online_request.reviewed_at = None

        online_request.save(
            update_fields=(
                "status",
                "reviewed_by",
                "reviewed_at",
                "updated_at",
            )
        )

        # Reassign to the association's currently configured receptionist.
        from .online_request_assignment_services import (
            assign_online_request_to_current_receptionist,
        )

        assign_online_request_to_current_receptionist(
            online_request,
            actor=actor,
        )

        _record_event(
            online_request=online_request,
            event_type=OnlineRequestEvent.Type.CORRECTION_SUBMITTED,
            actor=actor,
            description=response_text,
            request=request,
            metadata={
                "added_attachments": len(saved_attachments),
            },
        )

    except Exception:
        # File storage is not part of the database transaction.
        # Clean up uploaded files if the database transaction rolls back.
        if (
            pending_attachment is not None
            and pending_attachment.file
            and getattr(pending_attachment.file, "_committed", False)
        ):
            pending_attachment.file.delete(save=False)

        for attachment in saved_attachments:
            if attachment.file:
                attachment.file.delete(save=False)

        raise

    return online_request