from celery import shared_task
from django.core.exceptions import ImproperlyConfigured
from django.db.models import F
from django.utils import timezone

from .sms_outbox_models import OnlineRequestTrackingSMSOutbox
import logging

from celery import shared_task
from django.core.exceptions import ImproperlyConfigured
from django.db.models import F, Q
from django.utils import timezone

from .online_request_sms_services import (
    SMS_DISPATCH_COOLDOWN,
    enqueue_online_request_tracking_sms,
)
from .sms_outbox_models import OnlineRequestTrackingSMSOutbox


logger = logging.getLogger(__name__)

@shared_task(
    ignore_result=True,
    name="apps.secretariat.send_online_request_tracking_sms",
)
def send_online_request_tracking_sms(outbox_id):
    """
    Send the initial tracking SMS once.

    A conditional database update prevents duplicate deliveries
    from sending the same SMS more than once.
    """

    now = timezone.now()

    claimed = OnlineRequestTrackingSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestTrackingSMSOutbox.Status.PENDING,
    ).update(
        status=OnlineRequestTrackingSMSOutbox.Status.SENDING,
        attempt_count=F("attempt_count") + 1,
        started_at=now,
        last_error="",
        updated_at=now,
    )

    if claimed != 1:
        return "skipped"

    outbox = OnlineRequestTrackingSMSOutbox.objects.select_related(
        "online_request__member_profile"
    ).get(pk = outbox_id)

    try:
        from apps.accounts.sms_backends import (
            GhasedakRejectedError,
            send_ghasedak_tracking_sms,
        )

        result = send_ghasedak_tracking_sms(
            mobile = outbox.destination_mobile,
            tracking_code = outbox.tracking_code,
            member_type = outbox.online_request.member_profile.member_type,
        )

        if not isinstance(result, dict) or not result.get("message_id"):
            raise RuntimeError("Invalid SMS provider response.")

    except (ImproperlyConfigured, ValueError):
        OnlineRequestTrackingSMSOutbox.objects.filter(
            pk=outbox_id,
            status=OnlineRequestTrackingSMSOutbox.Status.SENDING,
        ).update(
            status=OnlineRequestTrackingSMSOutbox.Status.FAILED,
            last_error="تنظیمات پیامک یا اطلاعات مقصد معتبر نیست.",
            updated_at=timezone.now(),
        )
        return "failed"

    except GhasedakRejectedError:
        OnlineRequestTrackingSMSOutbox.objects.filter(
            pk=outbox_id,
            status=OnlineRequestTrackingSMSOutbox.Status.SENDING,
        ).update(
            status=OnlineRequestTrackingSMSOutbox.Status.FAILED,
            last_error="سرویس‌دهنده درخواست پیامک را صریحاً رد کرد.",
            updated_at=timezone.now(),
        )
        return "failed"

    except Exception as exc:
        # Never automatically retry an ambiguous SMS result.
        OnlineRequestTrackingSMSOutbox.objects.filter(
            pk=outbox_id,
            status=OnlineRequestTrackingSMSOutbox.Status.SENDING,
        ).update(
            status=OnlineRequestTrackingSMSOutbox.Status.UNKNOWN,
            last_error=(
                "نتیجه ارسال مشخص نیست؛ برای جلوگیری از پیامک تکراری، "
                "ارسال خودکار مجدد انجام نشد."
            ),
            updated_at=timezone.now(),
        )
        return f"unknown:{type(exc).__name__}"

    updated = OnlineRequestTrackingSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestTrackingSMSOutbox.Status.SENDING,
    ).update(
        status=OnlineRequestTrackingSMSOutbox.Status.SENT,
        provider_message_id=str(result["message_id"]),
        sent_at=timezone.now(),
        last_error="",
        updated_at=timezone.now(),
    )

    return "sent" if updated == 1 else "accepted_but_state_changed"

@shared_task(
    ignore_result=True,
    name="apps.secretariat.dispatch_pending_online_request_tracking_sms",
)
def dispatch_pending_online_request_tracking_sms():
    """
    Recover pending SMS outbox records that were not successfully
    dispatched to the Celery broker.
    """
    retry_before = timezone.now() - SMS_DISPATCH_COOLDOWN

    pending_ids = list(
        OnlineRequestTrackingSMSOutbox.objects.filter(
            status=OnlineRequestTrackingSMSOutbox.Status.PENDING,
        ).filter(
            Q(last_enqueued_at__isnull=True)
            | Q(last_enqueued_at__lte=retry_before)
        ).order_by(
            "created_at",
            "pk",
        ).values_list(
            "pk",
            flat=True,
        )[:100]
    )

    enqueued_count = 0

    for outbox_id in pending_ids:
        try:
            if enqueue_online_request_tracking_sms(outbox_id):
                enqueued_count += 1

        except Exception as exc:
            # Do not log provider/broker exception text.
            logger.warning(
                "SMS outbox dispatch failed: outbox_id=%s error_type=%s",
                outbox_id,
                type(exc).__name__,
            )

    return {
        "checked": len(pending_ids),
        "enqueued": enqueued_count,
    }

@shared_task(
    ignore_result=True,
    name="apps.secretariat.send_online_request_rejection_sms",
)
def send_online_request_rejection_sms(outbox_id):
    """Send one rejection SMS; ambiguous provider outcomes are marked UNKNOWN, never auto-retried."""
    from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox

    now = timezone.now()
    claimed = OnlineRequestRejectionSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestRejectionSMSOutbox.Status.PENDING,
    ).update(
        status=OnlineRequestRejectionSMSOutbox.Status.SENDING,
        attempt_count=F("attempt_count") + 1,
        started_at=now,
        last_error="",
        updated_at=now,
    )
    if claimed != 1:
        return "skipped"

    outbox = OnlineRequestRejectionSMSOutbox.objects.select_related(
        "online_request__member_profile"
    ).get(pk=outbox_id)

    try:
        from apps.accounts.sms_backends import send_ghasedak_rejection_sms

        result = send_ghasedak_rejection_sms(
            mobile=outbox.destination_mobile,
            tracking_code=outbox.tracking_code,
            member_type=outbox.member_type,
            reason=outbox.reason_excerpt,
        )
        if not isinstance(result, dict) or not result.get("message_id"):
            raise RuntimeError("Invalid SMS provider response.")
    except Exception as exc:
        definite_failure = isinstance(exc, (ImproperlyConfigured, ValueError)) or (
            type(exc).__name__ == "GhasedakRejectedError"
        )
        target_status = (
            OnlineRequestRejectionSMSOutbox.Status.FAILED
            if definite_failure else OnlineRequestRejectionSMSOutbox.Status.UNKNOWN
        )
        if type(exc).__name__ == "GhasedakRejectedError":
            # The backend sanitizes the provider response before raising this exception.
            # Retain the safe provider diagnostic for support/admin troubleshooting.
            safe_error = (str(exc) or "قاصدک درخواست ارسال را نپذیرفت.")[:500]
        elif definite_failure:
            safe_error = "سرویس پیامک یا اطلاعات گیرنده، ارسال را به‌صورت قطعی نپذیرفت."
        else:
            safe_error = "نتیجه ارسال از سمت سرویس‌دهنده مشخص نیست؛ برای جلوگیری از پیامک تکراری، ارسال خودکار انجام نمی‌شود."
        OnlineRequestRejectionSMSOutbox.objects.filter(
            pk=outbox_id,
            status=OnlineRequestRejectionSMSOutbox.Status.SENDING,
        ).update(
            status=target_status,
            last_error=safe_error,
            updated_at=timezone.now(),
        )
        logger.warning(
            "Rejection SMS dispatch ended: outbox_id=%s error_type=%s status=%s",
            outbox_id, type(exc).__name__, target_status,
        )
        return "failed" if definite_failure else "unknown"

    updated = OnlineRequestRejectionSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestRejectionSMSOutbox.Status.SENDING,
    ).update(
        status=OnlineRequestRejectionSMSOutbox.Status.SENT,
        provider_message_id=str(result["message_id"]),
        sent_at=timezone.now(),
        last_error="",
        updated_at=timezone.now(),
    )
    return "sent" if updated == 1 else "accepted_but_state_changed"


@shared_task(
    ignore_result=True,
    name="apps.secretariat.dispatch_pending_online_request_rejection_sms",
)
def dispatch_pending_online_request_rejection_sms():
    """Recover pending rejection SMS rows not successfully published to the Celery broker."""
    from .online_request_rejection_sms_services import (
        SMS_DISPATCH_COOLDOWN as REJECTION_SMS_DISPATCH_COOLDOWN,
        enqueue_online_request_rejection_sms,
    )
    from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox

    from datetime import timedelta

    now = timezone.now()
    stale_before = now - timedelta(minutes=10)
    # A worker may have died after the provider request started. Treat it as ambiguous,
    # never as pending, because the provider may already have accepted the SMS.
    OnlineRequestRejectionSMSOutbox.objects.filter(
        status=OnlineRequestRejectionSMSOutbox.Status.SENDING,
        started_at__lte=stale_before,
    ).update(
        status=OnlineRequestRejectionSMSOutbox.Status.UNKNOWN,
        last_error="پردازش ارسال بیش از ۱۰ دقیقه متوقف مانده است؛ نتیجه برای جلوگیری از ارسال تکراری نامشخص ثبت شد.",
        updated_at=now,
    )

    retry_before = now - REJECTION_SMS_DISPATCH_COOLDOWN
    pending_ids = list(
        OnlineRequestRejectionSMSOutbox.objects.filter(
            status=OnlineRequestRejectionSMSOutbox.Status.PENDING,
        ).filter(
            Q(last_enqueued_at__isnull=True) | Q(last_enqueued_at__lte=retry_before)
        ).order_by("created_at", "pk").values_list("pk", flat=True)[:100]
    )
    enqueued_count = 0
    for outbox_id in pending_ids:
        try:
            if enqueue_online_request_rejection_sms(outbox_id):
                enqueued_count += 1
        except Exception as exc:
            logger.warning(
                "Rejection SMS outbox dispatch failed: outbox_id=%s error_type=%s",
                outbox_id, type(exc).__name__,
            )
    return {"checked": len(pending_ids), "enqueued": enqueued_count}


# HMB_PWA_TASKS_V1
from . import pwa_tasks as _pwa_tasks  # noqa: F401  (register shared Celery tasks)


# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1
from . import online_request_returned_sms_tasks as _online_request_returned_sms_tasks  # noqa: F401
