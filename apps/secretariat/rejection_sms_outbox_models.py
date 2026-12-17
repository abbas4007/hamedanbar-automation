from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class OnlineRequestRejectionSMSOutbox(models.Model):
    """Durable, independent outbox for the SMS sent after an online request is rejected."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار ارسال"
        SENDING = "sending", "در حال ارسال"
        SENT = "sent", "ارسال تأییدشده"
        FAILED = "failed", "ارسال ناموفق"
        UNKNOWN = "unknown", "نتیجه ارسال نامشخص"

    online_request = models.OneToOneField(
        "secretariat.OnlineRequest",
        on_delete=models.PROTECT,
        related_name="rejection_sms_outbox",
        verbose_name="درخواست آنلاین",
    )
    destination_mobile = models.CharField(max_length=20, blank=True, verbose_name="شماره مقصد")
    tracking_code = models.CharField(max_length=32, verbose_name="کد پیگیری")
    member_type = models.CharField(max_length=16, verbose_name="نوع عضو")
    reason_excerpt = models.CharField(max_length=100, verbose_name="خلاصه علت رد در پیامک")
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
        verbose_name="وضعیت ارسال",
    )
    attempt_count = models.PositiveSmallIntegerField(default=0, verbose_name="تعداد تلاش ارسال")
    provider_message_id = models.CharField(max_length=100, blank=True, verbose_name="شناسه پیامک قاصدک")
    last_error = models.CharField(max_length=500, blank=True, verbose_name="آخرین خطا")
    started_at = models.DateTimeField(null=True, blank=True, verbose_name="زمان شروع ارسال")
    sent_at = models.DateTimeField(null=True, blank=True, verbose_name="زمان تأیید ارسال")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="آخرین تغییر")
    last_enqueued_at = models.DateTimeField(null=True, blank=True, verbose_name="آخرین زمان ورود به صف")
    last_retried_at = models.DateTimeField(null=True, blank=True, verbose_name="آخرین زمان تلاش مجدد")
    last_retried_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="retried_online_request_rejection_sms",
        verbose_name="عامل آخرین تلاش مجدد",
    )

    class Meta:
        verbose_name = "پیامک رد درخواست آنلاین"
        verbose_name_plural = "پیامک‌های رد درخواست آنلاین"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=("status", "created_at"), name="onreq_rej_sms_status_idx"),
            models.Index(fields=("status", "last_enqueued_at"), name="onreq_rej_sms_queue_idx"),
        ]

    def __str__(self):
        return f"{self.tracking_code} - {self.get_status_display()}"

    def delete(self, *args, **kwargs):
        raise ValidationError("سوابق پیامک رد درخواست قابل حذف نیستند.")
