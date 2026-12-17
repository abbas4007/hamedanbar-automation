from __future__ import annotations

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.utils import normalize_mobile

from .online_request_returned_sms_outbox_models import OnlineRequestReturnedSMSOutbox

logger = logging.getLogger(__name__)
SMS_DISPATCH_COOLDOWN = timedelta(minutes=5)


def enqueue_online_request_returned_sms(outbox_id: int) -> bool:
    """Claim and publish a pending returned-request SMS once per cooldown."""
    now = timezone.now()
    claimed = OnlineRequestReturnedSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestReturnedSMSOutbox.Status.PENDING,
    ).filter(
        Q(last_enqueued_at__isnull=True)
        | Q(last_enqueued_at__lte=now - SMS_DISPATCH_COOLDOWN)
    ).update(last_enqueued_at=now, updated_at=now)
    if claimed != 1:
        return False

    from .online_request_returned_sms_tasks import send_online_request_returned_sms

    send_online_request_returned_sms.apply_async(args=[outbox_id], retry=True)
    return True


def _safe_enqueue(outbox_id: int) -> None:
    try:
        enqueue_online_request_returned_sms(outbox_id)
    except Exception as exc:
        logger.warning(
            "Returned-request SMS queue publication failed: outbox_id=%s error_type=%s",
            outbox_id,
            type(exc).__name__,
        )


def ensure_online_request_returned_sms_outbox(*, online_request, event):
    """Create exactly one SMS outbox per RETURNED event and publish after commit."""
    if event is None or getattr(event, "event_type", None) != "returned":
        return None
    if getattr(event, "online_request_id", online_request.pk) != online_request.pk:
        raise ValidationError("رویداد عودت متعلق به این درخواست نیست.")

    profile = online_request.member_profile
    raw_mobile = getattr(profile.user, "mobile", "")
    try:
        mobile = normalize_mobile(raw_mobile) or ""
    except (ValidationError, TypeError, ValueError):
        mobile = ""

    member_type = str(getattr(profile, "member_type", "") or "").strip().lower()
    defaults = {
        "online_request": online_request,
        "destination_mobile": mobile,
        "tracking_code": str(online_request.reference_code or "").strip()[:32],
        "member_type": member_type,
    }
    if not mobile:
        defaults.update({
            "status": OnlineRequestReturnedSMSOutbox.Status.FAILED,
            "last_error": "شماره موبایل معتبر برای ارسال پیامک ثبت نشده است.",
        })
    elif member_type not in {"lawyer", "trainee"}:
        defaults.update({
            "status": OnlineRequestReturnedSMSOutbox.Status.FAILED,
            "last_error": "نوع عضو برای ارسال پیامک معتبر نیست.",
        })
    elif not defaults["tracking_code"]:
        defaults.update({
            "status": OnlineRequestReturnedSMSOutbox.Status.FAILED,
            "last_error": "کد پیگیری درخواست برای ساخت پیامک موجود نیست.",
        })

    outbox, _created = OnlineRequestReturnedSMSOutbox.objects.get_or_create(
        return_event=event,
        defaults=defaults,
    )
    if outbox.status == OnlineRequestReturnedSMSOutbox.Status.PENDING:
        transaction.on_commit(
            lambda outbox_id=outbox.pk: _safe_enqueue(outbox_id),
            robust=True,
        )
    return outbox
