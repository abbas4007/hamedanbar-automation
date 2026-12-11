
from django.db import models


class OnlineRequestTrackingSMSOutbox(models.Model):
    """
    Durable record for the single tracking SMS of an online request.

    The outbox is created in the same database transaction as the request.
    Celery only processes this record; it is not the source of truth.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار ارسال"
        SENDING = "sending", "در حال ارسال"
        SENT = "sent", "ارسال تأییدشده"
        FAILED = "failed", "ارسال ناموفق"
        UNKNOWN = "unknown", "نتیجه ارسال نامشخص"

    online_request = models.OneToOneField(
        "secretariat.OnlineRequest",
        on_delete=models.PROTECT,
        related_name="tracking_sms_outbox",
        verbose_name="درخواست آنلاین",
    )

    # Snapshot values: later profile changes must not alter this SMS.
    destination_mobile = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="شماره مقصد",
    )
    tracking_code = models.CharField(
        max_length=32,
        editable=False,
        verbose_name="کد پیگیری",
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
        verbose_name="وضعیت ارسال",
    )

    attempt_count = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="تعداد تلاش ارسال",
    )

    provider_message_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="شناسه پیامک قاصدک",
    )

    last_error = models.CharField(
        max_length=500,
        blank=True,
        verbose_name="آخرین خطا",
    )

    started_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="زمان شروع ارسال",
    )

    sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="زمان تأیید ارسال",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="زمان ایجاد",
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="آخرین تغییر",
    )

    class Meta:
        verbose_name = "پیامک کد پیگیری درخواست"
        verbose_name_plural = "پیامک‌های کد پیگیری درخواست"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(
                fields=("status", "created_at"),
                name="onreq_sms_status_created_idx",

            ),
            models.Index(
                fields = ("status", "last_enqueued_at"),
                name = "onreq_sms_status_enqueued_idx",
            ),
        ]

    def __str__(self):
        return f"{self.tracking_code} - {self.get_status_display()}"

    last_enqueued_at = models.DateTimeField(
        null = True,
        blank = True,
        verbose_name = "آخرین زمان ورود به صف",
        help_text = "زمان آخرین تلاش برای قراردادن پیامک در صف Celery",
    )