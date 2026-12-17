from __future__ import annotations

import json
import logging
from pathlib import Path
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone

from .pwa_models import WebPushOutbox, WebPushSubscription
from .pwa_services import DISPATCH_COOLDOWN, enqueue_webpush_outbox

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True, name="apps.secretariat.send_webpush_outbox")
def send_webpush_outbox(outbox_id):
    now = timezone.now()
    claimed = WebPushOutbox.objects.filter(
        pk=outbox_id, status=WebPushOutbox.Status.PENDING
    ).update(
        status=WebPushOutbox.Status.SENDING,
        attempt_count=F("attempt_count") + 1,
        last_error="",
        updated_at=now,
    )
    if claimed != 1:
        return "skipped"

    outbox = WebPushOutbox.objects.select_related("recipient").get(pk=outbox_id)
    private_key = str(getattr(settings, "WEBPUSH_VAPID_PRIVATE_KEY_PATH", "") or "").strip()
    subject = str(getattr(settings, "WEBPUSH_VAPID_SUBJECT", "") or "").strip()
    if not private_key or not Path(private_key).is_file() or not subject:
        WebPushOutbox.objects.filter(pk=outbox_id, status=WebPushOutbox.Status.SENDING).update(
            status=WebPushOutbox.Status.FAILED,
            last_error="تنظیم کلیدهای VAPID برای Push کامل نیست.",
            updated_at=timezone.now(),
        )
        return "not_configured"

    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        WebPushOutbox.objects.filter(pk=outbox_id, status=WebPushOutbox.Status.SENDING).update(
            status=WebPushOutbox.Status.FAILED,
            last_error="بسته pywebpush نصب نشده است.",
            updated_at=timezone.now(),
        )
        return "dependency_missing"

    subscriptions = list(WebPushSubscription.objects.filter(user_id=outbox.recipient_id, is_active=True))
    if not subscriptions:
        WebPushOutbox.objects.filter(pk=outbox_id, status=WebPushOutbox.Status.SENDING).update(
            status=WebPushOutbox.Status.NO_SUBSCRIPTIONS,
            last_error="برای این کاربر دستگاه Push فعالی ثبت نشده است.",
            updated_at=timezone.now(),
        )
        return "no_subscriptions"

    payload = json.dumps({
        "title": outbox.title,
        "body": (outbox.body or "برای مشاهده امن جزئیات، وارد سامانه شوید.")[:180],
        "url": outbox.target_url if outbox.target_url.startswith("/") and not outbox.target_url.startswith("//") else "/",
        "tag": f"hmdbareblagh-{outbox.pk}",
    }, ensure_ascii=False)

    success_count = 0
    failure_count = 0
    for subscription in subscriptions:
        try:
            response = webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=payload,
                vapid_private_key=private_key,
                vapid_claims={"sub": subject},
                ttl=3600,
                timeout=15,
            )
            status_code = getattr(response, "status_code", 201)
            if status_code <= 202:
                success_count += 1
                subscription.last_seen_at = timezone.now()
                subscription.save(update_fields=("last_seen_at", "updated_at"))
            else:
                failure_count += 1
        except WebPushException as exc:
            response = getattr(exc, "response", None)
            status_code = getattr(response, "status_code", None)
            if status_code in (404, 410):
                WebPushSubscription.objects.filter(pk=subscription.pk).update(is_active=False, updated_at=timezone.now())
            else:
                failure_count += 1
                logger.warning(
                    "Web-push delivery failed: outbox_id=%s subscription_id=%s status=%s",
                    outbox_id, subscription.pk, status_code or "unknown",
                )
        except Exception as exc:
            failure_count += 1
            logger.warning(
                "Web-push delivery failed: outbox_id=%s subscription_id=%s error_type=%s",
                outbox_id, subscription.pk, type(exc).__name__,
            )

    if success_count:
        status = WebPushOutbox.Status.SENT
        error = "" if not failure_count else f"ارسال به {success_count} دستگاه موفق و به {failure_count} دستگاه ناموفق بود."
    else:
        status = WebPushOutbox.Status.FAILED
        error = "ارسال Push به هیچ‌یک از دستگاه‌های فعال موفق نشد."
    WebPushOutbox.objects.filter(pk=outbox_id, status=WebPushOutbox.Status.SENDING).update(
        status=status,
        last_error=error,
        sent_at=timezone.now() if success_count else None,
        updated_at=timezone.now(),
    )
    return "sent" if success_count else "failed"


@shared_task(ignore_result=True, name="apps.secretariat.dispatch_pending_webpush_outbox")
def dispatch_pending_webpush_outbox():
    now = timezone.now()
    # A worker that died mid-request is not retried automatically: the push
    # provider may already have accepted the notification.
    WebPushOutbox.objects.filter(
        status=WebPushOutbox.Status.SENDING,
        updated_at__lte=now - timedelta(minutes=10),
    ).update(
        status=WebPushOutbox.Status.FAILED,
        last_error="پردازش Push بیش از ۱۰ دقیقه متوقف مانده است؛ نتیجه برای جلوگیری از اعلان تکراری نامشخص ثبت شد.",
        updated_at=now,
    )
    retry_before = now - DISPATCH_COOLDOWN
    pending_ids = list(
        WebPushOutbox.objects.filter(status=WebPushOutbox.Status.PENDING).filter(
            Q(last_enqueued_at__isnull=True) | Q(last_enqueued_at__lte=retry_before)
        ).order_by("created_at", "pk").values_list("pk", flat=True)[:100]
    )
    enqueued = 0
    for outbox_id in pending_ids:
        try:
            enqueued += int(enqueue_webpush_outbox(outbox_id))
        except Exception as exc:
            logger.warning("Web-push dispatch queue failed: outbox_id=%s error_type=%s", outbox_id, type(exc).__name__)
    return {"checked": len(pending_ids), "enqueued": enqueued}
