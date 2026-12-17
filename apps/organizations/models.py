from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Association(models.Model):
    """A bar association. The application currently uses one association."""

    name = models.CharField(max_length=200, verbose_name="نام کانون")
    code = models.CharField(max_length=30, unique=True, verbose_name="کد کانون")
    is_active = models.BooleanField(default=True, verbose_name="فعال")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="تاریخ ایجاد")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="آخرین ویرایش")

    class Meta:
        verbose_name = "کانون"
        verbose_name_plural = "کانون‌ها"
        ordering = ("name",)

    def __str__(self):
        return self.name


class OrganizationalUnit(models.Model):
    """A hierarchical unit belonging to an association."""
    class UnitType(models.TextChoices):
        BOARD = "board", "هیئت‌مدیره"
        SECRETARIAT = "secretariat", "دبیرخانه"
        COMMISSION = "commission", "کمیسیون"
        PROSECUTION = "prosecution", "دادسرا"
        DISCIPLINARY_COURT = "disciplinary_court", "دادگاه انتظامی"
        TRAINING = "training", "کارآموزی"
        DEPARTMENT = "department", "اداره و واحد اجرایی"
        OTHER = "other", "سایر"

    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="units",
        verbose_name="کانون",
    )
    name = models.CharField(max_length=150, verbose_name="نام واحد")
    code = models.CharField(max_length=30, verbose_name="کد واحد")
    unit_type = models.CharField(
        max_length=32,
        choices=UnitType.choices,
        default=UnitType.OTHER,
        db_index=True,
        verbose_name="نوع واحد سازمانی",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
        verbose_name="واحد بالادستی",
    )
    is_active = models.BooleanField(default=True, verbose_name="فعال")
    is_routable = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="قابل ارجاع در گردش نامه",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "واحد سازمانی"
        verbose_name_plural = "واحدهای سازمانی"
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(
                fields=("association", "code"),
                name="org_unit_code_unique",
            ),
        ]

    def clean(self):
        super().clean()

        if self.association_id and self.is_active and not self.association.is_active:
            raise ValidationError({"association": "واحد فعال نمی‌تواند متعلق به کانون غیرفعال باشد."})

        if not self.parent_id:
            return

        if self.parent.association_id != self.association_id:
            raise ValidationError({"parent": "واحد بالادستی باید متعلق به همین کانون باشد."})

        if self.is_active and not self.parent.is_active:
            raise ValidationError({"parent": "واحد فعال نمی‌تواند زیرمجموعه واحد غیرفعال باشد."})

        ancestor = self.parent
        visited = set()
        while ancestor is not None:
            if self.pk and ancestor.pk == self.pk:
                raise ValidationError({"parent": "ایجاد چرخه در ساختار واحدها مجاز نیست."})
            if ancestor.pk in visited:
                raise ValidationError({"parent": "ساختار والدین دارای چرخه است."})
            visited.add(ancestor.pk)
            ancestor = ancestor.parent

    def __str__(self):
        return f"{self.name} - {self.association.name}"


class StaffMembership(models.Model):
    """Historical employment relationship between a user and an association."""

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال"
        INACTIVE = "inactive", "غیرفعال"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="staff_memberships",
        verbose_name="کاربر",
    )
    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="staff_memberships",
        verbose_name="کانون",
    )
    employee_number = models.CharField(max_length=50, blank=True, verbose_name="شماره پرسنلی")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
        verbose_name="وضعیت همکاری",
    )
    joined_at = models.DateField(default=timezone.localdate, verbose_name="تاریخ شروع همکاری")
    ended_at = models.DateField(null=True, blank=True, verbose_name="تاریخ پایان همکاری")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "عضویت کارمند"
        verbose_name_plural = "عضویت کارکنان"
        constraints = [
            models.UniqueConstraint(
                fields=("association", "user"),
                name="org_staff_user_association_unique",
            ),
            models.UniqueConstraint(
                fields=("association", "employee_number"),
                condition=~Q(employee_number=""),
                name="org_staff_employee_number_unique",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="active", ended_at__isnull=True)
                    | Q(status="inactive", ended_at__isnull=False)
                ),
                name="org_staff_status_end_consistent",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True) | Q(ended_at__gte=F("joined_at")),
                name="org_staff_end_after_join",
            ),
        ]

    def clean(self):
        super().clean()

        if self.ended_at and self.ended_at < self.joined_at:
            raise ValidationError({"ended_at": "تاریخ پایان همکاری نمی‌تواند قبل از شروع باشد."})

        if self.status == self.Status.ACTIVE and self.ended_at is not None:
            raise ValidationError({"ended_at": "همکاری فعال نباید تاریخ پایان داشته باشد."})

        if self.status == self.Status.INACTIVE and self.ended_at is None:
            raise ValidationError({"ended_at": "برای همکاری غیرفعال باید تاریخ پایان ثبت شود."})

        if self.status == self.Status.ACTIVE and self.association_id and not self.association.is_active:
            raise ValidationError({"association": "همکاری فعال نمی‌تواند متعلق به کانون غیرفعال باشد."})

        if self.user_id:
            from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
            from apps.members.models import MemberProfile

            if not self.user.is_active and self.status == self.Status.ACTIVE:
                raise ValidationError({"user": "حساب کاربری غیرفعال نمی‌تواند همکاری فعال داشته باشد."})

            if MemberProfile.objects.filter(user_id=self.user_id).exists():
                raise ValidationError({"user": "حساب دارای پرونده عضویت وکالت یا کارآموزی است."})

            is_staff_account = self.user.groups.filter(
                name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
            ).exists()
            if not is_staff_account:
                raise ValidationError({"user": "کاربر باید عضو گروه کارکنان یا مدیران باشد."})

    def __str__(self):
        return f"{self.user} - {self.association.name}"


class UnitAssignment(models.Model):
    """Current or historical assignment of an employee to an organizational unit."""

    class Role(models.TextChoices):
        STAFF = "staff", "کارمند واحد"
        UNIT_MANAGER = "unit_manager", "مسئول واحد"

    membership = models.ForeignKey(
        StaffMembership,
        on_delete=models.PROTECT,
        related_name="assignments",
        verbose_name="عضویت کارمند",
    )
    unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete=models.PROTECT,
        related_name="staff_assignments",
        verbose_name="واحد سازمانی",
    )
    title = models.CharField(max_length=150, blank=True, verbose_name="سمت")
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.STAFF,
        db_index=True,
        verbose_name="نقش در واحد",
    )
    is_primary = models.BooleanField(default=True, verbose_name="واحد اصلی")
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="فعال")
    started_at = models.DateField(default=timezone.localdate, verbose_name="تاریخ شروع")
    ended_at = models.DateField(null=True, blank=True, verbose_name="تاریخ پایان")

    class Meta :
        verbose_name = "انتساب سازمانی"
        verbose_name_plural = "انتساب‌های سازمانی"

        constraints = [
            models.UniqueConstraint(
                fields = ("membership",),
                condition = Q(is_active = True, is_primary = True),
                name = "org_one_active_primary_unit",
            ),
            models.UniqueConstraint(
                fields = ("membership", "unit"),
                condition = Q(is_active = True),
                name = "org_one_active_unit_assignment",
            ),
            models.UniqueConstraint(
                fields = ("unit",),
                condition = Q(is_active = True, role = "unit_manager"),
                name = "org_one_active_unit_manager",
            ),
            models.CheckConstraint(
                condition = (
                        Q(is_active = True, ended_at__isnull = True)
                        | Q(is_active = False, ended_at__isnull = False)
                ),
                name = "org_assignment_active_end_consistent",
            ),
            models.CheckConstraint(
                condition = (
                        Q(ended_at__isnull = True)
                        | Q(ended_at__gte = F("started_at"))
                ),
                name = "org_assignment_end_after_start",
            ),
        ]
    def clean(self):
        super().clean()

        if self.membership_id and self.unit_id:
            membership = self.membership
            unit = self.unit
            # HMB_STAFF_UNIT_SCOPE_V1: legacy restricted-unit rows remain endable; new/re-targeted rows are blocked.
            validate_unit_scope = self._state.adding
            if self.pk and not self._state.adding:
                old_unit_id = type(self).objects.filter(pk=self.pk).values_list("unit_id", flat=True).first()
                validate_unit_scope = old_unit_id != self.unit_id
            if validate_unit_scope:
                from .staff_unit_policy import is_staff_assignable_unit
                if not is_staff_assignable_unit(unit):
                    raise ValidationError({"unit": "انتساب کارمند به هیئت‌مدیره، کمیسیون یا زیرواحدهای آن‌ها مجاز نیست."})

            if membership.association_id != unit.association_id:
                raise ValidationError({"unit": "واحد انتخاب‌شده متعلق به کانون این کارمند نیست."})

            if self.started_at < membership.joined_at:
                raise ValidationError({"started_at": "تاریخ انتساب نمی‌تواند قبل از شروع همکاری باشد."})

            if membership.ended_at and self.started_at > membership.ended_at:
                raise ValidationError({"started_at": "تاریخ انتساب بعد از پایان همکاری است."})

            if self.is_active:
                if membership.status != StaffMembership.Status.ACTIVE or membership.ended_at is not None:
                    raise ValidationError({"membership": "برای کارمند غیرفعال، انتساب فعال مجاز نیست."})
                if not unit.is_active or not unit.association.is_active:
                    raise ValidationError({"unit": "انتساب فعال به واحد یا کانون غیرفعال مجاز نیست."})
                if self.ended_at is not None:
                    raise ValidationError({"ended_at": "انتساب فعال نباید تاریخ پایان داشته باشد."})
            elif self.ended_at is None:
                raise ValidationError({"ended_at": "برای انتساب غیرفعال باید تاریخ پایان ثبت شود."})

        if self.ended_at and self.ended_at < self.started_at:
            raise ValidationError({"ended_at": "تاریخ پایان نمی‌تواند قبل از شروع باشد."})

        if (
            self.membership_id
            and self.membership.ended_at
            and self.ended_at
            and self.ended_at > self.membership.ended_at
        ):
            raise ValidationError({"ended_at": "تاریخ پایان انتساب نمی‌تواند بعد از پایان همکاری باشد."})

    def __str__(self):
        return f"{self.membership.user} - {self.unit.name}"

# Association-wide leadership positions.
from .leadership_models import AssociationLeadershipAssignment  # noqa: E402,F401
from .appointment_models import (
    MemberAssociationMembership,
    OrganizationalPosition,
    OrganizationalAppointment,
)  # noqa: E402,F401