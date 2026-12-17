from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class StaffDeliveryNotification(models.Model):
    """Persistent, idempotent in-app notification for a staff delivery event."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_delivery_notifications",
        verbose_name="دریافت‌کننده",
    )
    delivery = models.ForeignKey(
        "secretariat.Delivery",
        on_delete=models.PROTECT,
        related_name="staff_notifications",
        verbose_name="ارجاع مرتبط",
    )
    event = models.ForeignKey(
        "secretariat.DeliveryEvent",
        on_delete=models.PROTECT,
        related_name="staff_notifications",
        verbose_name="رویداد مبدأ",
    )
    kind = models.CharField(max_length=32, db_index=True, verbose_name="نوع رویداد")
    title = models.CharField(max_length=180, verbose_name="عنوان")
    message = models.CharField(max_length=500, blank=True, verbose_name="پیام")
    dedupe_key = models.CharField(max_length=180, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = "اعلان گردش نامه کارکنان"
        verbose_name_plural = "اعلان‌های گردش نامه کارکنان"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=("recipient", "read_at", "-created_at"), name="staff_dnot_inbox_idx"),
        ]

    @property
    def is_read(self):
        return self.read_at is not None

    def mark_as_read(self):
        if self.read_at is None:
            self.read_at = timezone.now()
            self.save(update_fields=("read_at",))

    def clean(self):
        super().clean()
        if self.event_id and self.delivery_id and self.event.delivery_id != self.delivery_id:
            raise ValidationError({"event": "رویداد باید متعلق به همین ارجاع باشد."})

    def __str__(self):
        return f"{self.title} - {self.recipient_id}"


class WebPushSubscription(models.Model):
    """One browser/device Push API subscription bound to one authenticated user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webpush_subscriptions",
        verbose_name="کاربر",
    )
    endpoint = models.CharField(max_length=2048, unique=True, verbose_name="نشانی اشتراک Push")
    p256dh = models.CharField(max_length=255, verbose_name="کلید عمومی دستگاه")
    auth = models.CharField(max_length=255, verbose_name="کلید احراز هویت دستگاه")
    user_agent = models.CharField(max_length=512, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "دستگاه اعلان Push"
        verbose_name_plural = "دستگاه‌های اعلان Push"
        indexes = [models.Index(fields=("user", "is_active"), name="webpush_user_active_idx")]

    def __str__(self):
        return f"Push subscription {self.pk} for user {self.user_id}"


class WebPushOutbox(models.Model):
    """Durable, deduplicated push dispatch record; in-app notifications stay authoritative."""

    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار ارسال"
        SENDING = "sending", "در حال ارسال"
        SENT = "sent", "ارسال‌شده"
        FAILED = "failed", "ارسال ناموفق"
        NO_SUBSCRIPTIONS = "no_subscriptions", "بدون دستگاه فعال"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webpush_outbox_items",
        verbose_name="دریافت‌کننده",
    )
    source_key = models.CharField(max_length=180, unique=True, editable=False)
    title = models.CharField(max_length=180)
    body = models.CharField(max_length=300, blank=True)
    target_url = models.CharField(max_length=500, default="/")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True, default="")
    last_enqueued_at = models.DateTimeField(null=True, blank=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "صف ارسال اعلان Push"
        verbose_name_plural = "صف ارسال اعلان‌های Push"
        ordering = ("created_at", "pk")
        indexes = [
            models.Index(fields=("status", "created_at"), name="webpush_status_created_idx"),
            models.Index(fields=("status", "last_enqueued_at"), name="webpush_status_queue_idx"),
        ]

    def __str__(self):
        return f"{self.source_key} - {self.get_status_display()}"
