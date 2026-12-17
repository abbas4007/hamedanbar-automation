from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .pwa_models import WebPushOutbox

DISPATCH_COOLDOWN = timedelta(minutes=5)


def webpush_is_configured():
    private_path = str(getattr(settings, "WEBPUSH_VAPID_PRIVATE_KEY_PATH", "") or "").strip()
    return bool(
        str(getattr(settings, "WEBPUSH_VAPID_PUBLIC_KEY", "") or "").strip()
        and private_path
        and Path(private_path).is_file()
        and str(getattr(settings, "WEBPUSH_VAPID_SUBJECT", "") or "").strip()
    )


def enqueue_webpush_outbox(outbox_id):
    """Claim a pending outbox row for broker publication; periodic Beat recovers failures."""
    if not webpush_is_configured():
        return False
    now = timezone.now()
    claimed = WebPushOutbox.objects.filter(
        pk=outbox_id,
        status=WebPushOutbox.Status.PENDING,
    ).filter(
        Q(last_enqueued_at__isnull=True) | Q(last_enqueued_at__lte=now - DISPATCH_COOLDOWN)
    ).update(last_enqueued_at=now, updated_at=now)
    if claimed != 1:
        return False

    from .pwa_tasks import send_webpush_outbox
    send_webpush_outbox.apply_async(args=[outbox_id], retry=True)
    return True


def create_push_outbox(*, source_key, recipient, title, body, target_url):
    """Persist a push intent in the same transaction as its in-app notification."""
    if not webpush_is_configured():
        return None
    safe_url = target_url if isinstance(target_url, str) and target_url.startswith("/") and not target_url.startswith("//") else "/"
    outbox, created = WebPushOutbox.objects.get_or_create(
        source_key=source_key,
        defaults={
            "recipient": recipient,
            "title": (title or "اعلان جدید")[:180],
            # Never include letter/request text on a lock screen.
            "body": (body or "برای مشاهده امن جزئیات، وارد سامانه شوید.")[:300],
            "target_url": safe_url[:500],
        },
    )
    if outbox.status == WebPushOutbox.Status.PENDING:
        transaction.on_commit(
            lambda pk=outbox.pk: _safe_enqueue(pk),
            robust=True,
        )
    return outbox


def _safe_enqueue(outbox_id):
    try:
        enqueue_webpush_outbox(outbox_id)
    except Exception:
        # The durable PENDING row is recovered by the Beat dispatcher.
        import logging
        logging.getLogger(__name__).exception("Could not enqueue web-push outbox id=%s", outbox_id)
