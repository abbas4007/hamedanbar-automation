from django.conf import settings
from django.db import models


class StaffPasswordResetCode(models.Model):
    """Short-lived SMS challenge for staff password recovery.

    This table is deliberately separate from OTPCode: lawyer login OTPs and
    staff password-reset challenges have different purposes and lifecycles.
    Only a Django password hash of the raw code is persisted.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال"
        VERIFIED = "verified", "تأییدشده"
        USED = "used", "مصرف‌شده"
        INVALIDATED = "invalidated", "باطل‌شده"
        LOCKED = "locked", "مسدودشده"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_password_reset_codes",
        verbose_name="حساب کارکنان",
    )
    mobile_digest = models.CharField(max_length=64, verbose_name="اثر انگشت امن موبایل مقصد")
    code_hash = models.CharField(max_length=128, verbose_name="هش کد بازیابی")
    session_digest = models.CharField(
        max_length=64,
        db_index=True,
        verbose_name="شناسه امن نشست درخواست‌کننده",
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
        verbose_name="وضعیت",
    )
    attempts = models.PositiveSmallIntegerField(default=0, verbose_name="تلاش ناموفق")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="زمان ایجاد")
    expires_at = models.DateTimeField(db_index=True, verbose_name="زمان انقضا")
    verified_at = models.DateTimeField(null=True, blank=True, verbose_name="زمان تأیید")
    used_at = models.DateTimeField(null=True, blank=True, verbose_name="زمان مصرف")

    class Meta:
        verbose_name = "کد بازیابی رمز کارکنان"
        verbose_name_plural = "کدهای بازیابی رمز کارکنان"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(
                fields=("user", "created_at"),
                name="acc_staff_rst_user_time",
            ),
            models.Index(
                fields=("status", "expires_at"),
                name="acc_staff_rst_status_exp",
            ),
        ]

    def __str__(self):
        return f"بازیابی رمز کارکنان #{self.pk}"
