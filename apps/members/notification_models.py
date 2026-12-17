from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class MemberNotification(models.Model):
    """Persistent, idempotent in-app notification for a member/lawyer."""

    class Kind(models.TextChoices):
        DELIVERY_RECEIVED = "delivery_received", "ابلاغ جدید"
        REQUEST_IN_REVIEW = "request_in_review", "شروع بررسی درخواست"
        REQUEST_REGISTERED = "request_registered", "ثبت درخواست در دبیرخانه"
        REQUEST_REJECTED = "request_rejected", "رد درخواست"
        REQUEST_RETURNED = "request_returned", "عودت برای رفع نقص"
        REQUEST_CLOSED = "request_closed", "مختومه شدن درخواست"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="member_notifications",
        verbose_name="دریافت‌کننده",
    )
    kind = models.CharField(max_length=32, choices=Kind.choices, db_index=True)
    title = models.CharField(max_length=180, verbose_name="عنوان")
    message = models.CharField(max_length=500, blank=True, verbose_name="پیام")
    delivery = models.ForeignKey(
        "secretariat.Delivery",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="member_notifications",
        verbose_name="ابلاغ مرتبط",
    )
    online_request = models.ForeignKey(
        "secretariat.OnlineRequest",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="member_notifications",
        verbose_name="درخواست مرتبط",
    )
    # Unique event key makes notification creation safe against retries.
    dedupe_key = models.CharField(max_length=120, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = "اعلان عضو"
        verbose_name_plural = "اعلان‌های اعضا"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(delivery__isnull=False, online_request__isnull=True)
                    | Q(delivery__isnull=True, online_request__isnull=False)
                ),
                name="member_notif_target_xor",
            ),
        ]
        indexes = [
            models.Index(
                fields=("recipient", "read_at", "-created_at"),
                name="member_notif_inbox_idx",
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
        if bool(self.delivery_id) == bool(self.online_request_id):
            raise ValidationError("اعلان باید دقیقاً به یک ابلاغ یا درخواست مرتبط باشد.")
        if self.delivery_id and self.delivery.recipient_user_id != self.recipient_id:
            raise ValidationError({"recipient": "دریافت‌کننده اعلان باید همان گیرنده ابلاغ باشد."})
        if self.online_request_id and self.online_request.member_profile.user_id != self.recipient_id:
            raise ValidationError({"recipient": "دریافت‌کننده اعلان باید صاحب درخواست باشد."})

    def __str__(self) -> str:
        return f"{self.title} - {self.recipient_id}"

# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
