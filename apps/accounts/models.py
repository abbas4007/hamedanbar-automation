from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q

from .managers import CustomUserManager
from .utils import normalize_mobile, validate_mobile


class User(AbstractUser):
    """Shared account model for lawyers, employees, and administrators."""

    mobile = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        verbose_name="شماره موبایل",
        validators=[validate_mobile],
    )

    objects = CustomUserManager()

    # Staff/admin authenticate with username + password.
    # Lawyers use the separate mobile + OTP flow.
    USERNAME_FIELD = "username"

    def clean(self):
        super().clean()
        self.mobile = normalize_mobile(self.mobile)

    def save(self, *args, **kwargs):
        self.mobile = normalize_mobile(self.mobile)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.get_full_name().strip() or self.mobile or self.username

    class Meta:
        verbose_name = "کاربر"
        verbose_name_plural = "کاربران"


class OTPCode(models.Model):
    """Hashed, short-lived, single-use login code for a lawyer account."""

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال"
        USED = "used", "استفاده‌شده"
        INVALIDATED = "invalidated", "باطل‌شده"
        LOCKED = "locked", "مسدودشده"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="otp_codes",
        verbose_name="کاربر",
    )
    # Snapshot of the normalized destination at the time the code was sent.
    mobile = models.CharField(
        max_length=20,
        db_index=True,
        validators=[validate_mobile],
        verbose_name="شماره موبایل",
    )
    code_hash = models.CharField(
        max_length=128,
        verbose_name="هش کد یک‌بارمصرف",
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
        verbose_name="وضعیت",
    )
    attempts = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="تعداد تلاش ناموفق",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name="زمان ایجاد",
    )
    expires_at = models.DateTimeField(
        db_index=True,
        verbose_name="زمان انقضا",
    )
    verified_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="زمان تأیید",
    )

    def save(self, *args, **kwargs):
        self.mobile = normalize_mobile(self.mobile)
        super().save(*args, **kwargs)

    def __str__(self):
        masked_mobile = f"{self.mobile[:4]}****{self.mobile[-2:]}"
        return f"{masked_mobile} - {self.get_status_display()}"

    class Meta:
        verbose_name = "کد یک‌بارمصرف"
        verbose_name_plural = "کدهای یک‌بارمصرف"
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("user", "-created_at"),
                name="accounts_otp_user_created_idx",
            ),
            models.Index(
                fields=("mobile", "-created_at"),
                name = "otp_mobile_created_idx",
            ),
        ]
        constraints = [
            # At most one currently active code per user.
            models.UniqueConstraint(
                fields=("user",),
                condition=Q(status="active"),
                name="accounts_one_active_otp_user",
            ),
        ]
from .staff_password_reset_models import StaffPasswordResetCode

# HMB_INTERNAL_SMS_BACKEND_V1
from .development_sms_models import DevelopmentSMSMessage  # noqa: F401
