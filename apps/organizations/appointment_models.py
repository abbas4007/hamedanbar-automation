
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from uuid import uuid4

from .models import Association, OrganizationalUnit, StaffMembership


def generate_organizational_position_code():
    """Create an opaque, collision-resistant code for a user-defined position."""
    return f"position-{uuid4().hex}"


class ImmutableHistoryQuerySet(models.QuerySet):
    """Prevent destructive or bulk modification of organizational history."""

    def update(self, **kwargs):
        raise ValidationError(
            "تغییر سوابق فقط از مسیر سرویس‌های مجاز امکان‌پذیر است."
        )

    def delete(self):
        raise ValidationError("سوابق سازمانی قابل حذف نیستند.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("ویرایش گروهی سوابق سازمانی مجاز نیست.")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "ایجاد گروهی سوابق سازمانی مجاز نیست."
        )


HistoryManager = models.Manager.from_queryset(ImmutableHistoryQuerySet)


class MemberAssociationMembership(models.Model):
    """
    Historical professional membership of a lawyer/trainee in an association.

    MemberProfile.membership_status remains the current professional status
    during the compatibility phase.
    """

    member_profile = models.ForeignKey(
        "members.MemberProfile",
        on_delete=models.PROTECT,
        related_name="association_memberships",
        verbose_name="پرونده عضو",
    )

    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="member_association_memberships",
        verbose_name="کانون",
    )

    # Nullable because some legacy profiles have no reliable membership date.
    started_at = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ شروع عضویت در کانون",
    )

    ended_at = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ پایان عضویت در کانون",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_member_association_memberships",
        verbose_name="ثبت‌کننده",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    objects = HistoryManager()

    class Meta:
        verbose_name = "عضویت حرفه‌ای در کانون"
        verbose_name_plural = "عضویت‌های حرفه‌ای در کانون"
        ordering = ("-started_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("member_profile",),
                condition=Q(ended_at__isnull=True),
                name="org_one_current_member_bar",
            ),
            models.CheckConstraint(
                condition=(
                    Q(ended_at__isnull=True)
                    | Q(started_at__isnull=True)
                    | Q(ended_at__gte=F("started_at"))
                ),
                name="org_member_bar_end_after_start",
            ),
        ]
        indexes = [
            models.Index(
                fields=("association", "ended_at"),
                name="org_member_bar_assoc_end_idx",
            ),
        ]

    @property
    def is_current(self):
        return self.ended_at is None

    @property
    def is_eligible_for_appointment(self):
        profile = self.member_profile
        return (
            self.is_current
            and self.association.is_active
            and profile.user.is_active
            and profile.membership_status == "active"
        )

    def clean(self):
        super().clean()

        if self.member_profile_id:
            if self.member_profile.member_type not in ("lawyer", "trainee"):
                raise ValidationError({
                    "member_profile": "فقط وکیل یا کارآموز می‌تواند عضویت حرفه‌ای داشته باشد."
                })

        if (
            self.started_at
            and self.ended_at
            and self.ended_at < self.started_at
        ):
            raise ValidationError({
                "ended_at": "تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد."
            })

        if (
            self.ended_at is None
            and self.started_at
            and self.started_at > timezone.localdate()
        ):
            raise ValidationError({
                "started_at": "تاریخ شروع عضویت فعال نمی‌تواند در آینده باشد."
            })

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
            return super().save(*args, **kwargs)

        previous = type(self).objects.get(pk=self.pk)

        if previous.ended_at is not None:
            raise ValidationError(
                "عضویت پایان‌یافته قابل ویرایش نیست."
            )

        immutable_fields = (
            "member_profile_id",
            "association_id",
            "started_at",
            "created_by_id",
        )

        if any(
            getattr(previous, field) != getattr(self, field)
            for field in immutable_fields
        ):
            raise ValidationError(
                "اطلاعات اصلی عضویت قابل تغییر نیست؛ فقط تاریخ پایان مجاز است."
            )

        if self.ended_at is None:
            raise ValidationError(
                "برای تغییر عضویت فعال فقط ثبت تاریخ پایان مجاز است."
            )

        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("سوابق عضویت حرفه‌ای قابل حذف نیستند.")

    def __str__(self):
        return f"{self.member_profile} - {self.association}"


class OrganizationalPosition(models.Model):
    """Association-specific catalog of organizational positions."""

    class Scope(models.TextChoices):
        ASSOCIATION = "association", "سطح کل کانون"
        UNIT = "unit", "سطح واحد سازمانی"

    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="organizational_positions",
        verbose_name="کانون",
    )

    # HMB_POSITION_INTERNAL_CODE_V1: code is an internal key, never entered by an operator.
    code = models.SlugField(
        max_length=64,
        default=generate_organizational_position_code,
        editable=False,
        verbose_name="شناسه داخلی سامانه",
    )

    title = models.CharField(
        max_length=150,
        verbose_name="عنوان سمت",
    )

    scope = models.CharField(
        max_length=20,
        choices=Scope.choices,
        default=Scope.UNIT,
        verbose_name="محدوده سمت",
    )

    unit_type = models.CharField(
        max_length=32,
        choices=[
            ("", "بدون محدودیت نوع واحد"),
            *OrganizationalUnit.UnitType.choices,
        ],
        blank=True,
        default="",
        verbose_name="نوع واحد مجاز",
    )

    # None means unlimited.
    max_active_holders = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="حداکثر متصدیان هم‌زمان",
        help_text="خالی یعنی بدون محدودیت تعداد.",
    )

    allow_members = models.BooleanField(
        default=False,
        verbose_name="امکان انتصاب وکیل یا کارآموز",
    )

    eligible_member_types = models.JSONField(
        default=list,
        blank=True,
        verbose_name="انواع عضو مجاز",
        help_text="مقادیر lawyer و trainee؛ لیست خالی یعنی همه انواع عضو.",
    )

    allow_staff = models.BooleanField(
        default=False,
        verbose_name="امکان انتصاب کارمند",
    )

    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="فعال",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تعریف سمت سازمانی"
        verbose_name_plural = "تعریف سمت‌های سازمانی"
        ordering = ("association", "title")
        constraints = [
            models.UniqueConstraint(
                fields=("association", "code"),
                name="org_position_assoc_code_uniq",
            ),
        ]
        permissions = [
            (
                "manage_organizational_positions",
                "مدیریت سمت‌های سازمانی",
            ),
        ]

    def clean(self):
        super().clean()

        allowed_types = {"lawyer", "trainee"}
        configured_types = set(self.eligible_member_types or [])

        if not configured_types.issubset(allowed_types):
            raise ValidationError({
                "eligible_member_types": "نوع عضویت انتخاب‌شده معتبر نیست."
            })

        if not self.allow_members and configured_types:
            raise ValidationError({
                "eligible_member_types": "برای سمتی که اعضا مجاز نیستند، نوع عضو تعریف نکنید."
            })

        if not self.allow_members and not self.allow_staff:
            raise ValidationError(
                "حداقل یک گروه مجاز برای انتصاب باید انتخاب شود."
            )

        if (
            self.max_active_holders is not None
            and self.max_active_holders < 1
        ):
            raise ValidationError({
                "max_active_holders": "حداکثر تعداد متصدیان باید حداقل یک نفر باشد."
            })

        if (
            self.scope == self.Scope.ASSOCIATION
            and self.unit_type
        ):
            raise ValidationError({
                "unit_type": "سمت در سطح کانون به نوع واحد وابسته نیست."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} - {self.association}"


class OrganizationalAppointment(models.Model):
    """
    Professional-member appointment. The staff FK remains only for legacy history.

    New appointments must reference a professional membership; legacy staff rows remain endable.
    """

    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="organizational_appointments",
        verbose_name="کانون",
    )

    unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="organizational_appointments",
        verbose_name="واحد سازمانی",
    )

    position = models.ForeignKey(
        OrganizationalPosition,
        on_delete=models.PROTECT,
        related_name="appointments",
        verbose_name="سمت",
    )

    member_association_membership = models.ForeignKey(
        MemberAssociationMembership,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="appointments",
        verbose_name="عضویت حرفه‌ای",
    )

    staff_membership = models.ForeignKey(
        StaffMembership,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="organizational_appointments",
        verbose_name="عضویت کارمندی",
    )

    # Snapshot protects historical display when a position is renamed.
    position_title_snapshot = models.CharField(
        max_length=150,
        blank=True,
        verbose_name="عنوان سمت هنگام انتصاب",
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

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_organizational_appointments",
        verbose_name="ثبت‌کننده انتصاب",
    )

    notes = models.TextField(
        blank=True,
        verbose_name="توضیحات",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    objects = HistoryManager()

    class Meta:
        verbose_name = "انتصاب سازمانی"
        verbose_name_plural = "انتصاب‌های سازمانی"
        ordering = ("-started_at", "-pk")
        permissions = [
            (
                "view_organizational_appointments",
                "مشاهده انتصاب‌های سازمانی",
            ),
            (
                "view_organizational_appointment_history",
                "مشاهده تاریخچه انتصاب‌های سازمانی",
            ),
            (
                "assign_organizational_appointments",
                "انتصاب افراد به سمت‌های سازمانی",
            ),
            (
                "end_organizational_appointments",
                "خاتمه مسئولیت‌های سازمانی",
            ),
        ]

        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        member_association_membership__isnull=False,
                        staff_membership__isnull=True,
                    )
                    | Q(
                        member_association_membership__isnull=True,
                        staff_membership__isnull=False,
                    )
                ),
                name="org_appt_exactly_one_source",
            ),
            models.CheckConstraint(
                condition=(
                    Q(ended_at__isnull=True)
                    | Q(ended_at__gte=F("started_at"))
                ),
                name="org_appt_end_after_start",
            ),

            # One active appointment per member for an association-level
            # position.
            models.UniqueConstraint(
                fields=("member_association_membership", "position"),
                condition=Q(
                    member_association_membership__isnull=False,
                    ended_at__isnull=True,
                    unit__isnull=True,
                ),
                name="org_appt_mem_assoc_active",
            ),
            models.UniqueConstraint(
                fields=(
                    "member_association_membership",
                    "position",
                    "unit",
                ),
                condition=Q(
                    member_association_membership__isnull=False,
                    ended_at__isnull=True,
                    unit__isnull=False,
                ),
                name="org_appt_mem_unit_active",
            ),
            models.UniqueConstraint(
                fields=("staff_membership", "position"),
                condition=Q(
                    staff_membership__isnull=False,
                    ended_at__isnull=True,
                    unit__isnull=True,
                ),
                name="org_appt_staff_assoc_active",
            ),
            models.UniqueConstraint(
                fields=("staff_membership", "position", "unit"),
                condition=Q(
                    staff_membership__isnull=False,
                    ended_at__isnull=True,
                    unit__isnull=False,
                ),
                name="org_appt_staff_unit_active",
            ),
        ]

        indexes = [
            models.Index(
                fields=("association", "position", "ended_at"),
                name="org_appt_assoc_pos_end_idx",
            ),
        ]

    @property
    def user(self):
        if self.member_association_membership_id:
            return self.member_association_membership.member_profile.user
        if self.staff_membership_id:
            return self.staff_membership.user
        return None

    @property
    def is_active(self):
        return (
            self.ended_at is None
            and self.started_at <= timezone.localdate()
        )

    def clean(self):
        super().clean()

        has_member_source = bool(self.member_association_membership_id)
        has_staff_source = bool(self.staff_membership_id)

        if has_member_source == has_staff_source:
            raise ValidationError(
                "انتصاب باید دقیقاً به یک عضویت حرفه‌ای یا کارمندی متصل باشد."
            )

        if self.position_id and self.association_id:
            if self.position.association_id != self.association_id:
                raise ValidationError({
                    "position": "سمت انتخاب‌شده متعلق به این کانون نیست."
                })

        if self.unit_id:
            if self.unit.association_id != self.association_id:
                raise ValidationError({
                    "unit": "واحد انتخاب‌شده متعلق به این کانون نیست."
                })

        if self.position_id:
            if self.position.scope == OrganizationalPosition.Scope.ASSOCIATION:
                if self.unit_id:
                    raise ValidationError({
                        "unit": "برای سمت در سطح کل کانون، واحد انتخاب نکنید."
                    })
            elif self.position.scope == OrganizationalPosition.Scope.UNIT:
                if not self.unit_id:
                    raise ValidationError({
                        "unit": "برای این سمت انتخاب واحد سازمانی الزامی است."
                    })

            if (
                self.unit_id
                and self.position.unit_type
                and self.unit.unit_type != self.position.unit_type
            ):
                raise ValidationError({
                    "unit": "نوع واحد با تعریف این سمت سازگار نیست."
                })

        active_appointment = self.ended_at is None
        enforce_position_eligibility = self._state.adding or active_appointment

        if has_member_source:
            membership = self.member_association_membership
            profile = membership.member_profile

            if membership.association_id != self.association_id:
                raise ValidationError({
                    "member_association_membership": "عضویت حرفه‌ای متعلق به این کانون نیست."
                })

            # Eligibility governs new/current appointments. When an active
            # appointment is being closed, a later policy change must not
            # prevent preserving its historical end date.
            if enforce_position_eligibility and self.position_id and not self.position.allow_members:
                raise ValidationError({
                    "position": "این سمت برای وکیل یا کارآموز قابل انتصاب نیست."
                })

            if (
                enforce_position_eligibility
                and self.position_id
                and self.position.eligible_member_types
                and profile.member_type not in self.position.eligible_member_types
            ):
                raise ValidationError({
                    "member_association_membership": "نوع عضویت شخص برای این سمت مجاز نیست."
                })

            if active_appointment:
                if not membership.is_eligible_for_appointment:
                    raise ValidationError({
                        "member_association_membership": "عضویت حرفه‌ای شخص برای انتصاب فعال معتبر نیست."
                    })

        if has_staff_source and self._state.adding:
            # HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: preserve old rows, reject new employee appointments.
            raise ValidationError({
                "staff_membership": "انتصاب تشکیلاتی فقط برای وکیل یا کارآموز است؛ برای کارمند از انتساب واحد استفاده کنید."
            })

        if has_staff_source:
            membership = self.staff_membership

            if membership.association_id != self.association_id:
                raise ValidationError({
                    "staff_membership": "عضویت کارمندی متعلق به این کانون نیست."
                })

            if enforce_position_eligibility and self.position_id and not self.position.allow_staff:
                raise ValidationError({
                    "position": "این سمت برای کارمند قابل انتصاب نیست."
                })

            if active_appointment:
                if (
                    membership.status != StaffMembership.Status.ACTIVE
                    or membership.ended_at is not None
                    or not membership.user.is_active
                ):
                    raise ValidationError({
                        "staff_membership": "عضویت کارمندی فعال نیست."
                    })

        if active_appointment:
            if self.association_id and not self.association.is_active:
                raise ValidationError({
                    "association": "انتصاب فعال در کانون غیرفعال مجاز نیست."
                })

            if self.position_id and not self.position.is_active:
                raise ValidationError({
                    "position": "سمت غیرفعال قابل انتصاب نیست."
                })

            if self.unit_id and not self.unit.is_active:
                raise ValidationError({
                    "unit": "واحد غیرفعال قابل انتصاب نیست."
                })

        source_started_at = None

        if has_member_source:
            source_started_at = (
                self.member_association_membership.started_at
            )
            source_ended_at = (
                self.member_association_membership.ended_at
            )
        elif has_staff_source:
            source_started_at = self.staff_membership.joined_at
            source_ended_at = self.staff_membership.ended_at

        if source_started_at and self.started_at < source_started_at:
            raise ValidationError({
                "started_at": "شروع مسئولیت نمی‌تواند قبل از شروع عضویت باشد."
            })

        if (
            source_ended_at
            and self.ended_at
            and self.ended_at > source_ended_at
        ):
            raise ValidationError({
                "ended_at": "پایان مسئولیت نمی‌تواند بعد از پایان عضویت باشد."
            })

        if active_appointment and self.started_at > timezone.localdate():
            raise ValidationError({
                "started_at": "انتصاب فعال نمی‌تواند تاریخ شروع آینده داشته باشد."
            })

    def save(self, *args, **kwargs):
        if self._state.adding:
            if not self.position_title_snapshot and self.position_id:
                self.position_title_snapshot = self.position.title

            self.full_clean()
            return super().save(*args, **kwargs)

        previous = type(self).objects.get(pk=self.pk)

        if previous.ended_at is not None:
            raise ValidationError(
                "انتصاب پایان‌یافته غیرقابل ویرایش است."
            )

        immutable_fields = (
            "association_id",
            "unit_id",
            "position_id",
            "member_association_membership_id",
            "staff_membership_id",
            "position_title_snapshot",
            "started_at",
            "created_by_id",
        )

        if any(
            getattr(previous, field) != getattr(self, field)
            for field in immutable_fields
        ):
            raise ValidationError(
                "اطلاعات اصلی انتصاب قابل تغییر نیست؛ فقط تاریخ پایان مجاز است."
            )

        if self.ended_at is None:
            raise ValidationError(
                "برای انتصاب فعال فقط ثبت تاریخ پایان مسئولیت مجاز است."
            )

        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("سوابق انتصاب سازمانی قابل حذف نیستند.")

    def __str__(self):
        return f"{self.user} - {self.position_title_snapshot}"
