from django.conf import settings
from django.db import models


class DevelopmentSMSMessage(models.Model):
    """Local-only SMS capture; never represents delivery to a mobile carrier."""

    class Kind(models.TextChoices):
        MEMBER_OTP = "member_otp", "کد ورود وکیل/کارآموز"
        STAFF_PASSWORD_RESET = "staff_password_reset", "بازیابی رمز کارمند"
        TRACKING = "tracking", "کد پیگیری درخواست"
        REJECTION = "rejection", "رد درخواست"
        RETURNED = "returned", "عودت برای رفع نقص"
        OTHER = "other", "سایر پیامک‌ها"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="development_sms_messages",
        verbose_name="حساب مرتبط",
    )
    destination_mobile = models.CharField(max_length=20, db_index=True, verbose_name="شماره مقصد")
    kind = models.CharField(max_length=32, choices=Kind.choices, default=Kind.OTHER, db_index=True, verbose_name="نوع پیامک")
    message = models.TextField(verbose_name="متن پیامک")
    transport = models.CharField(max_length=16, default="internal", editable=False, verbose_name="مسیر ارسال")
    is_sensitive = models.BooleanField(default=False, verbose_name="حاوی کد محرمانه")
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="زمان انقضای نمایش کد")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="زمان ثبت")

    class Meta:
        verbose_name = "پیامک داخلی توسعه"
        verbose_name_plural = "صندوق پیامک داخلی توسعه"
        ordering = ("-created_at", "-pk")
        indexes = [models.Index(fields=("kind", "-created_at"), name="accounts_dev_sms_kind_created_idx")]

    def __str__(self):
        masked = f"{self.destination_mobile[:4]}****{self.destination_mobile[-2:]}"
        return f"{self.get_kind_display()} - {masked} - {self.created_at:%Y-%m-%d %H:%M}"
