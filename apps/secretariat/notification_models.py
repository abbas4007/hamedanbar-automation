from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class SecretariatNotification(models.Model):
    """Per-user, persistent notification for active Secretariat staff."""

    class Kind(models.TextChoices):
        REQUEST_SUBMITTED = "request_submitted", "درخواست آنلاین جدید"
        CORRECTION_SUBMITTED = "correction_submitted", "ارسال پاسخ رفع نقص"
        ROUTED_TO_UNIT = "routed_to_unit", "ارجاع درخواست به واحد"
        ACTION_REQUIRED = "action_required", "اقدام جدید در درخواست"
        ACTION_RESPONSE = "action_response", "گزارش اقدام دریافت شد"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="secretariat_notifications",
        verbose_name="دریافت‌کننده",
    )
    online_request = models.ForeignKey(
        "secretariat.OnlineRequest",
        on_delete=models.PROTECT,
        related_name="secretariat_notifications",
        verbose_name="درخواست مرتبط",
    )
    event = models.ForeignKey(
        "secretariat.OnlineRequestEvent",
        on_delete=models.PROTECT,
        related_name="secretariat_notifications",
        verbose_name="رویداد مبدأ",
    )
    kind = models.CharField(
        max_length=32,
        choices=Kind.choices,
        db_index=True,
        verbose_name="نوع اعلان",
    )
    title = models.CharField(max_length=180, verbose_name="عنوان")
    message = models.CharField(max_length=500, blank=True, verbose_name="پیام")
    dedupe_key = models.CharField(max_length=150, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = "اعلان دبیرخانه"
        verbose_name_plural = "اعلان‌های دبیرخانه"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("recipient", "event"),
                name="sec_notif_rec_evt_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("recipient", "read_at", "-created_at"),
                name="sec_notif_inbox_idx",
            ),
        ]

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def mark_as_read(self) -> None:
        if self.read_at is None:
            self.read_at = timezone.now()
            self.save(update_fields=("read_at",))

    def clean(self):
        super().clean()
        if self.event_id and self.online_request_id:
            if self.event.online_request_id != self.online_request_id:
                raise ValidationError({"event": "رویداد باید متعلق به همین درخواست باشد."})

    def __str__(self) -> str:
        return f"{self.title} - {self.recipient_id}"

# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
