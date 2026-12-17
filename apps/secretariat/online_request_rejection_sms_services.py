from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.utils import normalize_mobile

from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox


SMS_DISPATCH_COOLDOWN = timedelta(minutes=5)
REJECTION_SMS_REASON_LIMIT = 90


def _enqueue_rejection_sms(outbox_id: int) -> bool:
    return enqueue_online_request_rejection_sms(outbox_id)


def enqueue_online_request_rejection_sms(outbox_id: int) -> bool:
    """Reserve a pending rejection SMS and publish it to Celery once per cooldown."""
    now = timezone.now()
    retry_before = now - SMS_DISPATCH_COOLDOWN
    claimed = OnlineRequestRejectionSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestRejectionSMSOutbox.Status.PENDING,
    ).filter(
        Q(last_enqueued_at__isnull=True) | Q(last_enqueued_at__lte=retry_before)
    ).update(last_enqueued_at=now, updated_at=now)
    if claimed != 1:
        return False

    from .tasks import send_online_request_rejection_sms

    # If Redis is unavailable, the periodic dispatcher will recover this row after the cooldown.
    send_online_request_rejection_sms.apply_async(args=[outbox_id], retry=True)
    return True


def ensure_online_request_rejection_sms_outbox(*, online_request):
    """Create the rejection SMS outbox in the rejection transaction; dispatch only after commit."""
    profile = online_request.member_profile
    raw_mobile = profile.user.mobile
    try:
        mobile = normalize_mobile(raw_mobile) or ""
    except (ValidationError, TypeError, ValueError):
        mobile = ""

    member_type = str(profile.member_type or "").strip().lower()
    reason = " ".join((online_request.decision_note or "").split())
    if len(reason) > REJECTION_SMS_REASON_LIMIT:
        reason_excerpt = reason[: REJECTION_SMS_REASON_LIMIT - 3].rstrip() + "..."
    else:
        reason_excerpt = reason

    defaults = {
        "destination_mobile": mobile,
        "tracking_code": online_request.reference_code,
        "member_type": member_type,
        "reason_excerpt": reason_excerpt,
    }
    if not mobile:
        defaults.update({
            "status": OnlineRequestRejectionSMSOutbox.Status.FAILED,
            "last_error": "شماره موبایل معتبر برای ارسال پیامک ثبت نشده است.",
        })
    elif member_type not in {"lawyer", "trainee"}:
        defaults.update({
            "status": OnlineRequestRejectionSMSOutbox.Status.FAILED,
            "last_error": "نوع عضو برای ارسال پیامک معتبر نیست.",
        })
    elif not reason_excerpt:
        defaults.update({
            "status": OnlineRequestRejectionSMSOutbox.Status.FAILED,
            "last_error": "علت رد برای ساخت پیامک موجود نیست.",
        })

    outbox, _created = OnlineRequestRejectionSMSOutbox.objects.get_or_create(
        online_request=online_request,
        defaults=defaults,
    )
    if outbox.status == OnlineRequestRejectionSMSOutbox.Status.PENDING:
        transaction.on_commit(
            lambda outbox_id=outbox.pk: _enqueue_rejection_sms(outbox_id),
            robust=True,
        )
    return outbox


@transaction.atomic
def retry_online_request_rejection_sms(*, online_request_id: int, actor):
    """Manually retry only definite failures; UNKNOWN is intentionally not retried automatically."""
    outbox = OnlineRequestRejectionSMSOutbox.objects.select_for_update().select_related(
        "online_request__member_profile__user"
    ).get(online_request_id=online_request_id)

    if outbox.online_request.status != "rejected":
        raise ValidationError("فقط پیامک مربوط به درخواست ردشده قابل ارسال مجدد است.")
    if outbox.status != OnlineRequestRejectionSMSOutbox.Status.FAILED:
        raise ValidationError("فقط پیامک‌های دارای خطای قطعی قابل تلاش مجدد هستند.")

    if not outbox.destination_mobile:
        try:
            mobile = normalize_mobile(outbox.online_request.member_profile.user.mobile) or ""
        except (ValidationError, TypeError, ValueError):
            mobile = ""
        if not mobile:
            raise ValidationError("شماره موبایل معتبر عضو ثبت نشده است؛ ابتدا شماره را اصلاح کنید.")
        outbox.destination_mobile = mobile

    if outbox.member_type not in {"lawyer", "trainee"}:
        raise ValidationError("نوع عضو برای ارسال پیامک معتبر نیست.")

    outbox.status = OnlineRequestRejectionSMSOutbox.Status.PENDING
    outbox.last_error = ""
    outbox.last_enqueued_at = None
    outbox.last_retried_at = timezone.now()
    outbox.last_retried_by = actor
    outbox.save(update_fields=(
        "destination_mobile", "status", "last_error", "last_enqueued_at",
        "last_retried_at", "last_retried_by", "updated_at",
    ))
    transaction.on_commit(
        lambda outbox_id=outbox.pk: _enqueue_rejection_sms(outbox_id),
        robust=True,
    )
    return outbox
