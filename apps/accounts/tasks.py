import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from .models import OTPCode


logger = logging.getLogger(__name__)

# مدت نگهداری سوابق OTP
OTP_CODE_RETENTION_DAYS = 30


@shared_task(
    ignore_result=True,
    name="apps.accounts.cleanup_expired_otp_codes",
)
def cleanup_expired_otp_codes():
    """
    Maintain OTP records safely.

    1. Invalidate expired active codes.
    2. Delete terminal OTP records older than the retention period.
    3. Never delete an active code that has not expired.
    """

    now = timezone.now()
    retention_cutoff = now - timedelta(
        days=OTP_CODE_RETENTION_DAYS
    )

    terminal_statuses = (
        OTPCode.Status.USED,
        OTPCode.Status.INVALIDATED,
        OTPCode.Status.LOCKED,
    )

    with transaction.atomic():
        # Expired active codes must no longer remain ACTIVE.
        invalidated_count = OTPCode.objects.filter(
            status=OTPCode.Status.ACTIVE,
            expires_at__lte=now,
        ).update(
            status=OTPCode.Status.INVALIDATED,
        )

        # Remove only old codes that are already unusable.
        deleted_count, _ = OTPCode.objects.filter(
            status__in=terminal_statuses,
            created_at__lt=retention_cutoff,
        ).delete()

    logger.info(
        (
            "OTP cleanup completed: "
            "expired_invalidated=%s deleted=%s retention_days=%s"
        ),
        invalidated_count,
        deleted_count,
        OTP_CODE_RETENTION_DAYS,
    )

    return {
        "expired_invalidated": invalidated_count,
        "deleted": deleted_count,
    }