from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.utils import normalize_mobile

from .sms_outbox_models import OnlineRequestTrackingSMSOutbox


SMS_DISPATCH_COOLDOWN = timedelta(minutes=5)


def enqueue_online_request_tracking_sms(outbox_id):
    """
    Atomically reserve a pending outbox record for dispatch.

    If publishing to Redis fails, last_enqueued_at is retained.
    The periodic dispatcher will retry after the cooldown.
    """
    now = timezone.now()
    retry_before = now - SMS_DISPATCH_COOLDOWN

    claimed = OnlineRequestTrackingSMSOutbox.objects.filter(
        pk=outbox_id,
        status=OnlineRequestTrackingSMSOutbox.Status.PENDING,
    ).filter(
        Q(last_enqueued_at__isnull=True)
        | Q(last_enqueued_at__lte=retry_before)
    ).update(
        last_enqueued_at=now,
        updated_at=now,
    )

    if claimed != 1:
        return False

    from .tasks import send_online_request_tracking_sms

    # On broker failure, keep the timestamp.
    # The periodic dispatcher will retry after five minutes.
    send_online_request_tracking_sms.apply_async(
        args=[outbox_id],
        retry=True,
    )

    return True


def _enqueue_tracking_sms(outbox_id):
    return enqueue_online_request_tracking_sms(outbox_id)


def ensure_online_request_tracking_sms_outbox(*, online_request):
    """
    Create one durable SMS outbox record for an online request
    and dispatch it only after the surrounding transaction commits.
    """
    mobile = online_request.member_profile.user.mobile

    try:
        mobile = normalize_mobile(mobile) or ""
    except (ValidationError, TypeError, ValueError):
        mobile = ""

    defaults = {
        "destination_mobile": mobile,
        "tracking_code": online_request.reference_code,
    }

    if not mobile:
        defaults.update({
            "status": OnlineRequestTrackingSMSOutbox.Status.FAILED,
            "last_error": "شماره موبایل معتبر برای ارسال پیامک ثبت نشده است.",
        })

    outbox, created = OnlineRequestTrackingSMSOutbox.objects.get_or_create(
        online_request=online_request,
        defaults=defaults,
    )

    if outbox.status == OnlineRequestTrackingSMSOutbox.Status.PENDING:
        transaction.on_commit(
            lambda outbox_id=outbox.pk: _enqueue_tracking_sms(outbox_id),
            robust=True,
        )

    return outbox