from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class OnlineRequestReturnedSMSOutbox(models.Model):
    """One durable SMS dispatch record per immutable RETURNED event."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار ارسال"
        SENDING = "sending", "در حال ارسال"
        SENT = "sent", "ارسال تأییدشده"
        FAILED = "failed", "ارسال ناموفق"
        UNKNOWN = "unknown", "نتیجه ارسال نامشخص"

    online_request = models.ForeignKey(
        "secretariat.OnlineRequest",
        on_delete=models.PROTECT,
        related_name="returned_sms_outboxes",
        verbose_name="درخواست آنلاین",
    )
    return_event = models.OneToOneField(
        "secretariat.OnlineRequestEvent",
        on_delete=models.PROTECT,
        related_name="returned_sms_outbox",
        verbose_name="رویداد عودت",
    )
    destination_mobile = models.CharField(max_length=20, blank=True, default="", verbose_name="شماره مقصد")
    tracking_code = models.CharField(max_length=32, verbose_name="کد پیگیری")
    member_type = models.CharField(max_length=16, verbose_name="نوع عضو")
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
        verbose_name="وضعیت ارسال",
    )
    attempt_count = models.PositiveSmallIntegerField(default=0, verbose_name="تعداد تلاش ارسال")
    provider_message_id = models.CharField(max_length=100, blank=True, default="", verbose_name="شناسه پیامک قاصدک")
    last_error = models.CharField(max_length=500, blank=True, default="", verbose_name="آخرین خطا")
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
        related_name="retried_online_request_returned_sms",
        verbose_name="عامل آخرین تلاش مجدد",
    )

    class Meta:
        verbose_name = "پیامک عودت درخواست آنلاین"
        verbose_name_plural = "پیامک‌های عودت درخواست آنلاین"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=("status", "created_at"), name="onreq_ret_sms_status_idx"),
            models.Index(fields=("status", "last_enqueued_at"), name="onreq_ret_sms_queue_idx"),
            models.Index(fields=("online_request", "created_at"), name="onreq_ret_sms_req_idx"),
        ]

    def clean(self):
        super().clean()
        if self.return_event_id and self.online_request_id:
            if self.return_event.online_request_id != self.online_request_id:
                raise ValidationError({"return_event": "رویداد عودت باید متعلق به همین درخواست باشد."})
            if self.return_event.event_type != "returned":
                raise ValidationError({"return_event": "فقط رویداد عودت برای این پیامک معتبر است."})

    def delete(self, *args, **kwargs):
        raise ValidationError("سوابق پیامک عودت درخواست قابل حذف نیستند.")

    def __str__(self):
        return f"{self.tracking_code} - {self.get_status_display()}"
