from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .models import Association, StaffMembership


class ImmutableLeadershipQuerySet(models.QuerySet):
    """Block bulk paths that would bypass the model's history safeguards."""

    def update(self, **kwargs):
        raise ValidationError(
            "تغییر انتصاب مدیریتی فقط از مسیر ثبت تاریخ پایان مسئولیت مجاز است."
        )

    def delete(self):
        raise ValidationError("سوابق انتصاب مدیریتی قابل حذف نیستند.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("ویرایش گروهی سوابق انتصاب مدیریتی مجاز نیست.")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("ایجاد گروهی انتصاب مدیریتی مجاز نیست؛ از سرویس انتصاب استفاده کنید.")


class AssociationLeadershipAssignment(models.Model):
    """Historical association-wide leadership appointment for a staff member.

    Ended appointments are immutable. The only permitted update to an active
    appointment is the one-way transition from ended_at=None to a date.
    Unit managers remain represented by UnitAssignment.Role.UNIT_MANAGER.
    """

    class Role(models.TextChoices):
        PRESIDENT = "president", "رئیس کانون"
        INTERNAL_MANAGER = "internal_manager", "مدیر داخلی"

    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="leadership_assignments",
        verbose_name="کانون",
    )
    membership = models.ForeignKey(
        StaffMembership,
        on_delete=models.PROTECT,
        related_name="leadership_assignments",
        verbose_name="کارمند کانون",
    )
    role = models.CharField(
        max_length=24,
        choices=Role.choices,
        db_index=True,
        verbose_name="سمت سازمانی",
    )
    started_at = models.DateField(
        default=timezone.localdate,
        verbose_name="تاریخ شروع مسئولیت",
    )
    ended_at = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ پایان مسئولیت",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = models.Manager.from_queryset(ImmutableLeadershipQuerySet)()

    class Meta:
        verbose_name = "انتصاب مدیریتی کانون"
        verbose_name_plural = "انتصاب‌های مدیریتی کانون"
        ordering = ("-started_at", "role", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("association", "role"),
                condition=Q(ended_at__isnull=True),
                name="org_active_assoc_lead_role",
            ),
            models.UniqueConstraint(
                fields=("membership",),
                condition=Q(ended_at__isnull=True),
                name="org_active_leadership_user",
            ),
            models.CheckConstraint(
                condition=(
                    Q(ended_at__isnull=True)
                    | Q(ended_at__gte=models.F("started_at"))
                ),
                name="org_lead_end_after_start",
            ),
        ]

    @property
    def is_active(self):
        return self.ended_at is None and self.started_at <= timezone.localdate()

    def clean(self):
        super().clean()

        # HMB_ASSOCIATION_LEADERSHIP_SEPARATION_V1: PRESIDENT remains a legacy value only. New president assignments
        # belong to OrganizationalAppointment and a lawyer/trainee membership.
        if self._state.adding and self.role == self.Role.PRESIDENT:
            raise ValidationError({
                "role": "رئیس کانون از مسیر انتصاب تشکیلاتی وکیل ثبت می‌شود؛ این بخش فقط برای مدیر داخلی است."
            })

        if not self.membership_id:
            return

        membership = self.membership
        if not self.association_id:
            self.association = membership.association

        if self.association_id != membership.association_id:
            raise ValidationError({
                "association": "کانون انتخاب‌شده با کانون محل عضویت کارمند یکسان نیست."
            })

        if self.started_at and self.started_at < membership.joined_at:
            raise ValidationError({
                "started_at": "تاریخ شروع مسئولیت نمی‌تواند قبل از شروع همکاری باشد."
            })

        if membership.ended_at and self.started_at and self.started_at > membership.ended_at:
            raise ValidationError({
                "started_at": "تاریخ شروع مسئولیت بعد از پایان همکاری است."
            })

        if self.ended_at and self.started_at and self.ended_at < self.started_at:
            raise ValidationError({
                "ended_at": "تاریخ پایان مسئولیت نمی‌تواند قبل از شروع آن باشد."
            })

        if membership.ended_at and self.ended_at and self.ended_at > membership.ended_at:
            raise ValidationError({
                "ended_at": "تاریخ پایان مسئولیت نمی‌تواند بعد از پایان همکاری باشد."
            })

        if self.ended_at is None:
            if self.started_at and self.started_at > timezone.localdate():
                raise ValidationError({
                    "started_at": "تاریخ شروع انتصاب فعال نمی‌تواند در آینده باشد."
                })
            if membership.status != StaffMembership.Status.ACTIVE or membership.ended_at is not None:
                raise ValidationError({
                    "membership": "انتصاب فعال فقط برای همکاری فعال مجاز است."
                })
            if not membership.user.is_active:
                raise ValidationError({
                    "membership": "حساب کاربری غیرفعال نمی‌تواند سمت مدیریتی فعال داشته باشد."
                })
            if not self.association.is_active:
                raise ValidationError({
                    "association": "انتصاب فعال در کانون غیرفعال مجاز نیست."
                })

    def save(self, *args, **kwargs):
        if self._state.adding:
            # Validate admin-created rows as well as service-created rows.
            self.full_clean()
            return super().save(*args, **kwargs)

        previous = type(self).objects.get(pk=self.pk)
        if previous.ended_at is not None:
            raise ValidationError("انتصاب خاتمه‌یافته غیرقابل ویرایش است.")

        immutable_fields = (
            "association_id",
            "membership_id",
            "role",
            "started_at",
        )
        if any(getattr(previous, field) != getattr(self, field) for field in immutable_fields):
            raise ValidationError(
                "اطلاعات اصلی انتصاب قابل تغییر نیست؛ فقط می‌توان تاریخ پایان را ثبت کرد."
            )

        if self.ended_at is None:
            raise ValidationError(
                "برای تغییر انتصاب فعال، فقط ثبت تاریخ پایان مسئولیت مجاز است."
            )

        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("سوابق انتصاب مدیریتی قابل حذف نیستند.")

    def __str__(self):
        return f"{self.get_role_display()} - {self.membership.user}"
