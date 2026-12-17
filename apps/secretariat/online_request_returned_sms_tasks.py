from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from django.core.exceptions import ImproperlyConfigured
from django.db.models import F, Q
from django.utils import timezone

from .online_request_returned_sms_outbox_models import OnlineRequestReturnedSMSOutbox
from .online_request_returned_sms_services import enqueue_online_request_returned_sms

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True, name="apps.secretariat.send_online_request_returned_sms")
def send_online_request_returned_sms(outbox_id):
    """Dispatch one return SMS; ambiguous provider outcomes are never auto-retried."""
    now = timezone.now()
    claimed = OnlineRequestReturnedSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestReturnedSMSOutbox.Status.PENDING,
    ).update(
        status=OnlineRequestReturnedSMSOutbox.Status.SENDING,
        attempt_count=F("attempt_count") + 1,
        started_at=now,
        last_error="",
        updated_at=now,
    )
    if claimed != 1:
        return "skipped"

    outbox = OnlineRequestReturnedSMSOutbox.objects.get(pk=outbox_id)
    try:
        from apps.accounts.sms_backends import send_ghasedak_returned_sms

        result = send_ghasedak_returned_sms(
            mobile=outbox.destination_mobile,
            tracking_code=outbox.tracking_code,
            member_type=outbox.member_type,
        )
        if not isinstance(result, dict) or not result.get("message_id"):
            raise RuntimeError("Invalid SMS provider response.")
    except Exception as exc:
        definite_failure = isinstance(exc, (ImproperlyConfigured, ValueError)) or (
            type(exc).__name__ == "GhasedakRejectedError"
        )
        target_status = (
            OnlineRequestReturnedSMSOutbox.Status.FAILED
            if definite_failure
            else OnlineRequestReturnedSMSOutbox.Status.UNKNOWN
        )
        safe_error = (
            "سرویس پیامک یا اطلاعات مقصد، ارسال پیامک عودت را به‌صورت قطعی نپذیرفت."
            if definite_failure
            else "نتیجه ارسال پیامک عودت مشخص نیست؛ برای جلوگیری از پیامک تکراری، ارسال خودکار مجدد انجام نمی‌شود."
        )
        OnlineRequestReturnedSMSOutbox.objects.filter(
            pk=outbox_id,
            status=OnlineRequestReturnedSMSOutbox.Status.SENDING,
        ).update(
            status=target_status,
            last_error=safe_error,
            updated_at=timezone.now(),
        )
        logger.warning(
            "Returned-request SMS dispatch ended: outbox_id=%s error_type=%s status=%s",
            outbox_id,
            type(exc).__name__,
            target_status,
        )
        return "failed" if definite_failure else "unknown"

    updated = OnlineRequestReturnedSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestReturnedSMSOutbox.Status.SENDING,
    ).update(
        status=OnlineRequestReturnedSMSOutbox.Status.SENT,
        provider_message_id=str(result["message_id"]),
        sent_at=timezone.now(),
        last_error="",
        updated_at=timezone.now(),
    )
    return "sent" if updated == 1 else "accepted_but_state_changed"


@shared_task(ignore_result=True, name="apps.secretariat.dispatch_pending_online_request_returned_sms")
def dispatch_pending_online_request_returned_sms():
    """Recover broker-pending rows; mark stale sends UNKNOWN to avoid duplicate SMS."""
    now = timezone.now()
    stale_before = now - timedelta(minutes=10)
    OnlineRequestReturnedSMSOutbox.objects.filter(
        status=OnlineRequestReturnedSMSOutbox.Status.SENDING,
        started_at__lte=stale_before,
    ).update(
        status=OnlineRequestReturnedSMSOutbox.Status.UNKNOWN,
        last_error="پردازش ارسال بیش از ۱۰ دقیقه متوقف مانده است؛ نتیجه برای جلوگیری از ارسال تکراری نامشخص ثبت شد.",
        updated_at=now,
    )

    retry_before = now - timedelta(minutes=5)
    pending_ids = list(
        OnlineRequestReturnedSMSOutbox.objects.filter(
            status=OnlineRequestReturnedSMSOutbox.Status.PENDING,
        ).filter(
            Q(last_enqueued_at__isnull=True) | Q(last_enqueued_at__lte=retry_before)
        ).order_by("created_at", "pk").values_list("pk", flat=True)[:100]
    )
    enqueued = 0
    for outbox_id in pending_ids:
        try:
            enqueued += int(enqueue_online_request_returned_sms(outbox_id))
        except Exception as exc:
            logger.warning(
                "Returned-request SMS recovery failed: outbox_id=%s error_type=%s",
                outbox_id,
                type(exc).__name__,
            )
    return {"checked": len(pending_ids), "enqueued": enqueued}
