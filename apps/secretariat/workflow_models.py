"""Versioned, association-specific workflow definitions for the secretariat.

Published workflow versions and their stages are immutable. A new revision is
created by cloning an active version, so letters already registered against an
older version keep their original workflow definition forever.
"""
from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment


class WorkflowDefinition(models.Model):
    """Stable identity for one association + letter-direction workflow."""

    class Direction(models.TextChoices):
        INCOMING = "incoming", "نامه وارده"
        OUTGOING = "outgoing", "نامه صادره"
        INTERNAL = "internal", "نامه داخلی"

    association = models.ForeignKey(
        Association,
        on_delete=models.PROTECT,
        related_name="secretariat_workflow_definitions",
        verbose_name="کانون",
    )
    direction = models.CharField(
        max_length=10,
        choices=Direction.choices,
        db_index=True,
        verbose_name="نوع نامه",
    )
    name = models.CharField(max_length=150, verbose_name="عنوان گردش کار")
    # Optional stable key lets code and future request types choose a non-default workflow.
    selection_key = models.SlugField(max_length=64, null=True, blank=True, verbose_name="کلید انتخاب برنامه‌ای")
    is_default = models.BooleanField(default=False, db_index=True, verbose_name="گردش کار پیش‌فرض این نوع نامه")
    is_enabled = models.BooleanField(default=True, db_index=True, verbose_name="فعال")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_secretariat_workflows",
        verbose_name="ایجادکننده",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="تاریخ ایجاد")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="آخرین تغییر")

    class Meta:
        verbose_name = "تعریف گردش کار دبیرخانه"
        verbose_name_plural = "تعریف‌های گردش کار دبیرخانه"
        ordering = ("association__name", "direction", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("association", "direction", "selection_key"),
                condition=Q(selection_key__isnull=False),
                name="sec_wf_key_unique",
            ),
            models.UniqueConstraint(
                fields=("association", "direction"),
                condition=Q(is_default=True),
                name="sec_wf_default_one",
            ),
        ]

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValidationError({"name": "عنوان گردش کار الزامی است."})
        if self.association_id and self.is_enabled and not self.association.is_active:
            raise ValidationError({"association": "گردش کار فعال باید متعلق به کانون فعال باشد."})
        if self.direction not in self.Direction.values:
            raise ValidationError({"direction": "نوع نامه برای گردش کار معتبر نیست."})
        if self.selection_key == "":
            self.selection_key = None
        siblings = type(self).objects.filter(association_id=self.association_id, direction=self.direction)
        if self.pk:
            siblings = siblings.exclude(pk=self.pk)
        if self._state.adding and siblings.exists() and not self.selection_key and not self.is_default:
            raise ValidationError({"selection_key": "برای تعریف چند گردش کار از یک نوع نامه، کلید انتخاب برنامه‌ای یکتا الزامی است."})
        if self.is_default and siblings.filter(is_default=True).exists():
            raise ValidationError({"is_default": "برای این نوع نامه، یک گردش کار پیش‌فرض دیگر ثبت شده است."})

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.get(pk=self.pk)
            if (
                previous.association_id != self.association_id
                or previous.direction != self.direction
                or previous.name != self.name
                or previous.selection_key != self.selection_key
            ):
                raise ValidationError("کانون، نوع نامه و عنوان اصلی تعریف گردش کار پس از ایجاد قابل تغییر نیستند.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} - {self.association.name}"


class ImmutableWorkflowVersionQuerySet(models.QuerySet):
    """Do not allow queryset writes to bypass version transition safeguards."""

    def update(self, **kwargs):
        raise ValidationError("تغییر نسخه گردش کار فقط از مسیر سرویس انتشار مجاز است.")

    def delete(self):
        raise ValidationError("نسخه‌های گردش کار از سوابق سامانه حذف نمی‌شوند.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("ویرایش گروهی نسخه‌های گردش کار مجاز نیست.")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("ایجاد گروهی نسخه گردش کار مجاز نیست.")


class WorkflowVersion(models.Model):
    """A draft, active, or retired immutable revision of a workflow."""

    class Status(models.TextChoices):
        DRAFT = "draft", "پیش‌نویس"
        ACTIVE = "active", "فعال"
        RETIRED = "retired", "منسوخ‌شده"

    definition = models.ForeignKey(
        WorkflowDefinition,
        on_delete=models.PROTECT,
        related_name="versions",
        verbose_name="تعریف گردش کار",
    )
    version_number = models.PositiveSmallIntegerField(verbose_name="شماره نسخه")
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
        verbose_name="وضعیت نسخه",
    )
    change_note = models.CharField(max_length=300, blank=True, verbose_name="شرح تغییرات")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_secretariat_workflow_versions",
        verbose_name="تهیه‌کننده نسخه",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="تاریخ ایجاد نسخه")
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="activated_secretariat_workflow_versions",
        verbose_name="منتشرکننده نسخه",
    )
    activated_at = models.DateTimeField(null=True, blank=True, verbose_name="زمان انتشار")

    objects = models.Manager.from_queryset(ImmutableWorkflowVersionQuerySet)()

    class Meta:
        verbose_name = "نسخه گردش کار"
        verbose_name_plural = "نسخه‌های گردش کار"
        ordering = ("-version_number", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("definition", "version_number"),
                name="sec_wf_version_number_uniq",
            ),
            models.UniqueConstraint(
                fields=("definition",),
                condition=Q(status="active"),
                name="sec_wf_one_active_version",
            ),
        ]

    def clean(self):
        super().clean()
        if self.version_number is None or self.version_number < 1:
            raise ValidationError({"version_number": "شماره نسخه باید حداقل یک باشد."})
        if self.status in (self.Status.ACTIVE, self.Status.RETIRED):
            if not self.activated_by_id or not self.activated_at:
                raise ValidationError("نسخه منتشرشده باید منتشرکننده و زمان انتشار داشته باشد.")
            if self.definition_id and not self.definition.association.is_active:
                raise ValidationError({"definition": "انتشار گردش کار برای کانون غیرفعال مجاز نیست."})
        elif self.status == self.Status.DRAFT:
            if self.activated_by_id or self.activated_at:
                raise ValidationError("نسخه پیش‌نویس نباید اطلاعات انتشار داشته باشد.")
        else:
            raise ValidationError({"status": "وضعیت نسخه گردش کار معتبر نیست."})

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
            return super().save(*args, **kwargs)

        previous = type(self).objects.get(pk=self.pk)
        immutable_fields = (
            "definition_id",
            "version_number",
            "created_by_id",
            "created_at",
        )
        if any(getattr(previous, field) != getattr(self, field) for field in immutable_fields):
            raise ValidationError("هویت و شماره نسخه گردش کار قابل تغییر نیست.")

        if previous.status == self.Status.DRAFT:
            if self.status not in (self.Status.DRAFT, self.Status.ACTIVE):
                raise ValidationError("نسخه پیش‌نویس فقط قابل انتشار است.")
        elif previous.status == self.Status.ACTIVE and self.status == self.Status.RETIRED:
            if (
                previous.change_note != self.change_note
                or previous.activated_by_id != self.activated_by_id
                or previous.activated_at != self.activated_at
            ):
                raise ValidationError("نسخه منتشرشده فقط با انتشار نسخه جدید منسوخ می‌شود.")
        else:
            raise ValidationError("نسخه منتشرشده یا منسوخ‌شده قابل ویرایش نیست.")

        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("نسخه منتشرشده یا منسوخ‌شده قابل حذف نیست.")
        if self.stages.exists():
            raise ValidationError("برای حفظ سوابق، ابتدا نسخه پیش‌نویس دارای مرحله را حذف نکنید.")
        return super().delete(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status == self.Status.DRAFT

    def __str__(self):
        return f"نسخه {self.version_number} - {self.definition.name}"


class ImmutableWorkflowStageQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("تغییر مرحله فقط در نسخه پیش‌نویس گردش کار مجاز است.")

    def delete(self):
        raise ValidationError("حذف گروهی مراحل گردش کار مجاز نیست.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("ویرایش گروهی مراحل گردش کار مجاز نیست.")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("ایجاد گروهی مراحل گردش کار مجاز نیست.")


class WorkflowStage(models.Model):
    """One ordered stage and its responsible organizational role."""

    class AssigneeRole(models.TextChoices):
        UNIT = "unit", "واحد سازمانی (همه اعضای مجاز واحد)"
        UNIT_MANAGER = "unit_manager", "مدیر واحد"
        UNIT_STAFF = "unit_staff", "کارمند واحد"
        SPECIFIC_EMPLOYEE = "specific_employee", "کارمند مشخص"
        PRESIDENT = "president", "رئیس کانون"
        INTERNAL_MANAGER = "internal_manager", "مدیر داخلی"
        PREVIOUS_ACTOR = "previous_actor", "ارجاع‌دهنده قبلی"

    class Action(models.TextChoices):
        APPROVE = "approve", "تأیید"
        REJECT = "reject", "رد"
        REFER = "refer", "ارجاع به مرحله بعد"
        RETURN = "return", "بازگشت به مرحله قبل"
        REQUEST_CHANGES = "request_changes", "درخواست اصلاح"
        COMMENT = "comment", "ثبت نظر بدون تغییر مرحله"
        DELEGATE = "delegate", "واگذاری به کارمند دیگر"
        COMPLETE_DELEGATION = "complete_delegation", "ارسال گزارش به مقام ارجاع‌دهنده"
        HOLD = "hold", "توقف / انتظار پاسخ"
        RESUME = "resume", "ادامه گردش کار"

    version = models.ForeignKey(
        WorkflowVersion,
        on_delete=models.PROTECT,
        related_name="stages",
        verbose_name="نسخه گردش کار",
    )
    position = models.PositiveSmallIntegerField(verbose_name="ترتیب مرحله")
    name = models.CharField(max_length=150, verbose_name="عنوان مرحله")
    assignee_role = models.CharField(
        max_length=24,
        choices=AssigneeRole.choices,
        verbose_name="مسئول مرحله",
    )
    target_unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="secretariat_workflow_stages",
        verbose_name="واحد مسئول",
    )
    target_membership = models.ForeignKey(
        StaffMembership,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="secretariat_workflow_stages",
        verbose_name="کارمند مسئول مشخص",
    )
    delegation_unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="secretariat_workflow_delegation_stages",
        verbose_name="واحد مجاز برای واگذاری از سمت مدیریتی",
        help_text="در صورت تعیین، واگذاری مدیریتی فقط به این واحد محدود می‌شود؛ در غیر این صورت مقصد هنگام اقدام انتخاب می‌شود.",
    )
    due_days = models.PositiveSmallIntegerField(default=0, verbose_name="مهلت رسیدگی (روز)")
    allowed_actions = models.JSONField(default=list, verbose_name="اقدام‌های مجاز")
    instructions = models.TextField(blank=True, verbose_name="توضیح مرحله")

    objects = models.Manager.from_queryset(ImmutableWorkflowStageQuerySet)()

    class Meta:
        verbose_name = "مرحله گردش کار"
        verbose_name_plural = "مراحل گردش کار"
        ordering = ("position", "pk")

    def clean(self):
        super().clean()
        errors = {}
        if self.position is None or self.position < 1 or self.position > 30:
            errors["position"] = "ترتیب مرحله باید بین ۱ تا ۳۰ باشد."
        if not (self.name or "").strip():
            errors["name"] = "عنوان مرحله الزامی است."
        if self.version_id and self.version.status != WorkflowVersion.Status.DRAFT:
            errors["version"] = "فقط نسخه پیش‌نویس قابل تغییر است."
        if self.due_days is None or self.due_days > 365:
            errors["due_days"] = "مهلت رسیدگی باید بین صفر تا ۳۶۵ روز باشد؛ صفر یعنی بدون مهلت."

        unit_roles = (
            self.AssigneeRole.UNIT,
            self.AssigneeRole.UNIT_MANAGER,
            self.AssigneeRole.UNIT_STAFF,
        )
        specific_employee = self.assignee_role == self.AssigneeRole.SPECIFIC_EMPLOYEE
        association_roles = (
            self.AssigneeRole.PRESIDENT,
            self.AssigneeRole.INTERNAL_MANAGER,
            self.AssigneeRole.PREVIOUS_ACTOR,
        )
        if self.assignee_role in unit_roles and not self.target_unit_id:
            errors["target_unit"] = "برای مسئولیت مبتنی بر واحد، انتخاب واحد الزامی است."
        elif self.assignee_role in association_roles and (self.target_unit_id or self.target_membership_id):
            errors["target_unit"] = "برای این نوع مسئولیت، واحد یا کارمند مشخص انتخاب نکنید."
        elif self.assignee_role == self.AssigneeRole.SPECIFIC_EMPLOYEE and not self.target_membership_id:
            errors["target_membership"] = "برای مسئول مشخص، انتخاب کارمند الزامی است."
        elif self.assignee_role != self.AssigneeRole.SPECIFIC_EMPLOYEE and self.target_membership_id:
            errors["target_membership"] = "انتخاب کارمند مشخص فقط برای نوع مسئولیت کارمند مشخص مجاز است."
        elif self.assignee_role not in self.AssigneeRole.values:
            errors["assignee_role"] = "نوع مسئول مرحله معتبر نیست."

        if self.target_unit_id and self.version_id:
            association_id = self.version.definition.association_id
            if self.target_unit.association_id != association_id:
                errors["target_unit"] = "واحد مرحله باید متعلق به کانون همین گردش کار باشد."
            elif (
                not self.target_unit.is_active
                or not self.target_unit.association.is_active
                or not self.target_unit.is_routable
            ):
                errors["target_unit"] = "واحد مرحله باید فعال و قابل ارجاع در گردش مکاتبات باشد."

        if self.target_membership_id and self.version_id:
            membership = self.target_membership
            association_id = self.version.definition.association_id
            if membership.association_id != association_id:
                errors["target_membership"] = "کارمند انتخاب‌شده متعلق به کانون همین گردش کار نیست."
            elif membership.status != StaffMembership.Status.ACTIVE or membership.ended_at is not None:
                errors["target_membership"] = "فقط کارمند دارای همکاری فعال قابل انتخاب است."
            elif not membership.user.is_active:
                errors["target_membership"] = "حساب کاربری کارمند انتخاب‌شده فعال نیست."
            elif self.target_unit_id and not UnitAssignment.objects.filter(
                membership=membership,
                unit_id=self.target_unit_id,
                is_active=True,
                ended_at__isnull=True,
            ).exists():
                errors["target_membership"] = "این کارمند در حال حاضر به واحد انتخاب‌شده منتسب نیست."

        actions = self.allowed_actions
        # COMPLETE_DELEGATION is a service-only report action for an exact
        # delegated employee delivery; it is never configured on a workflow stage.
        valid_actions = set(self.Action.values) - {self.Action.COMPLETE_DELEGATION}
        if not isinstance(actions, list) or not actions:
            errors["allowed_actions"] = "حداقل یک اقدام مجاز انتخاب کنید."
        elif any(action not in valid_actions for action in actions) or len(actions) != len(set(actions)):
            errors["allowed_actions"] = "یکی از اقدام‌های انتخاب‌شده معتبر نیست یا تکراری است."

        delegation_roles = (
            self.AssigneeRole.PRESIDENT,
            self.AssigneeRole.INTERNAL_MANAGER,
        )
        if self.delegation_unit_id:
            if self.assignee_role not in delegation_roles:
                errors["delegation_unit"] = "واحد واگذاری فقط برای مرحله رئیس کانون یا مدیر داخلی مجاز است."
            elif self.version_id:
                delegation_unit = self.delegation_unit
                association_id = self.version.definition.association_id
                if delegation_unit.association_id != association_id:
                    errors["delegation_unit"] = "واحد واگذاری باید متعلق به کانون همین گردش کار باشد."
                elif (
                    not delegation_unit.is_active
                    or not delegation_unit.association.is_active
                    or not delegation_unit.is_routable
                ):
                    errors["delegation_unit"] = "واحد واگذاری باید فعال و قابل ارجاع باشد."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.version_id and self.version.status != WorkflowVersion.Status.DRAFT:
                raise ValidationError("افزودن مرحله به نسخه منتشرشده مجاز نیست.")
            self.full_clean()
            return super().save(*args, **kwargs)

        previous = type(self).objects.get(pk=self.pk)
        if previous.version_id != self.version_id:
            raise ValidationError("انتقال مرحله بین نسخه‌های گردش کار مجاز نیست.")
        if previous.version.status != WorkflowVersion.Status.DRAFT:
            raise ValidationError("مراحل نسخه منتشرشده یا منسوخ‌شده قابل ویرایش نیستند.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.version.status != WorkflowVersion.Status.DRAFT:
            raise ValidationError("مراحل نسخه منتشرشده یا منسوخ‌شده قابل حذف نیستند.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.position}. {self.name}"


class WorkflowRun(models.Model):
    """The immutable workflow-version snapshot selected for a registered letter.

    Runtime transitions are intentionally handled in the next implementation
    step; this row already guarantees that editing/publishing a newer workflow
    cannot change the version associated with an existing letter.
    """

    class Status(models.TextChoices):
        RUNNING = "running", "در جریان"
        COMPLETED = "completed", "تکمیل‌شده"
        REJECTED = "rejected", "ردشده"
        CANCELED = "canceled", "لغوشده"
        ON_HOLD = "on_hold", "متوقف / در انتظار پاسخ"

    letter = models.OneToOneField(
        "secretariat.Letter",
        on_delete=models.PROTECT,
        related_name="workflow_run",
        verbose_name="نامه",
    )
    version = models.ForeignKey(
        WorkflowVersion,
        on_delete=models.PROTECT,
        related_name="runs",
        verbose_name="نسخه ثبت‌شده گردش کار",
    )
    current_stage = models.ForeignKey(
        WorkflowStage,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="current_runs",
        verbose_name="مرحله جاری",
    )
    current_delivery = models.ForeignKey(
        "secretariat.Delivery",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="current_workflow_runs",
        verbose_name="تحویل جاری گردش کار",
    )
    current_due_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="مهلت مرحله جاری",
        help_text="مهلت اجرای مرحله در گردش کار؛ در مدل Delivery ذخیره نمی‌شود.",
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.RUNNING,
        db_index=True,
        verbose_name="وضعیت اجرا",
    )
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="started_secretariat_workflow_runs",
        verbose_name="ثبت‌کننده شروع گردش کار",
    )
    started_at = models.DateTimeField(default=timezone.now, verbose_name="زمان شروع")
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="زمان پایان")

    class Meta:
        verbose_name = "اجرای گردش کار نامه"
        verbose_name_plural = "اجراهای گردش کار نامه"
        ordering = ("-started_at", "-pk")

    def clean(self):
        super().clean()
        errors = {}
        if self.letter_id and self.version_id:
            definition = self.version.definition
            if definition.association_id != self.letter.association_id:
                errors["version"] = "نسخه گردش کار متعلق به کانون این نامه نیست."
            if definition.direction != self.letter.direction:
                errors["version"] = "نوع نامه با نوع گردش کار انتخاب‌شده یکسان نیست."
        if self.current_stage_id and self.version_id:
            if self.current_stage.version_id != self.version_id:
                errors["current_stage"] = "مرحله جاری باید متعلق به نسخه ثبت‌شده باشد."
        if self.current_delivery_id and self.letter_id:
            if self.current_delivery.letter_id != self.letter_id:
                errors["current_delivery"] = "تحویل جاری باید متعلق به همین نامه باشد."
        active_states = (self.Status.RUNNING, self.Status.ON_HOLD)
        if self.status in active_states and self.completed_at is not None:
            errors["completed_at"] = "اجرای فعال یا متوقف نباید زمان پایان داشته باشد."
        if self.status not in active_states and self.completed_at is None:
            errors["completed_at"] = "برای اجرای پایان‌یافته، زمان پایان الزامی است."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"گردش کار {self.letter} - نسخه {self.version.version_number}"


class ImmutableWorkflowActionLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("تاریخچه اقدامات گردش کار قابل ویرایش گروهی نیست.")

    def delete(self):
        raise ValidationError("تاریخچه اقدامات گردش کار قابل حذف گروهی نیست.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("ویرایش گروهی تاریخچه اقدامات گردش کار مجاز نیست.")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("ایجاد گروهی تاریخچه اقدامات گردش کار مجاز نیست.")


class WorkflowActionLog(models.Model):
    """Append-only audit record for every runtime workflow action.

    DeliveryEvent remains the letter-office timeline. This dedicated record
    adds the workflow version/stage transition context without mutating old
    delivery events or re-attributing earlier actions.
    """

    workflow_run = models.ForeignKey(
        WorkflowRun, on_delete=models.PROTECT, related_name="action_logs", verbose_name="اجرای گردش کار"
    )
    delivery = models.ForeignKey(
        "secretariat.Delivery", on_delete=models.PROTECT, related_name="workflow_action_logs", verbose_name="تحویل مبنا"
    )
    created_delivery = models.ForeignKey(
        "secretariat.Delivery", on_delete=models.PROTECT, null=True, blank=True,
        related_name="created_by_workflow_actions", verbose_name="تحویل ایجادشده"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="secretariat_workflow_actions", verbose_name="اقدام‌کننده"
    )
    action = models.CharField(max_length=24, choices=WorkflowStage.Action.choices, verbose_name="اقدام")
    from_stage = models.ForeignKey(
        WorkflowStage, on_delete=models.PROTECT, related_name="workflow_actions_from", verbose_name="مرحله مبدأ"
    )
    to_stage = models.ForeignKey(
        WorkflowStage, on_delete=models.PROTECT, null=True, blank=True,
        related_name="workflow_actions_to", verbose_name="مرحله مقصد"
    )
    delegated_to = models.ForeignKey(
        StaffMembership, on_delete=models.PROTECT, null=True, blank=True,
        related_name="delegated_secretariat_workflow_actions", verbose_name="کارمند دریافت‌کننده واگذاری"
    )
    description = models.TextField(blank=True, verbose_name="توضیحات")
    metadata = models.JSONField(default=dict, blank=True, verbose_name="اطلاعات تکمیلی")
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="زمان اقدام")

    objects = models.Manager.from_queryset(ImmutableWorkflowActionLogQuerySet)()

    class Meta:
        verbose_name = "اقدام گردش کار"
        verbose_name_plural = "تاریخچه اقدامات گردش کار"
        ordering = ("occurred_at", "pk")
        indexes = [
            models.Index(fields=("workflow_run", "occurred_at"), name="sec_wf_action_run_time_idx"),
            models.Index(fields=("created_delivery", "action"), name="sec_wf_action_child_idx"),
            # Supports the exact latest-actor lookup for a workflow stage.
            models.Index(
                fields=("workflow_run", "to_stage", "-occurred_at", "-id"),
                name="sec_wf_prev_actor_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.workflow_run_id and self.delivery_id:
            if self.workflow_run.letter_id != self.delivery.letter_id:
                errors["delivery"] = "تحویل باید متعلق به نامه اجرای گردش کار باشد."
        for field in ("from_stage", "to_stage"):
            stage_id = getattr(self, f"{field}_id")
            if stage_id and self.workflow_run_id and getattr(self, field).version_id != self.workflow_run.version_id:
                errors[field] = "مرحله باید متعلق به نسخه ثابت همین اجرا باشد."
        if self.created_delivery_id and self.workflow_run_id:
            if self.created_delivery.letter_id != self.workflow_run.letter_id:
                errors["created_delivery"] = "تحویل مقصد باید متعلق به همان نامه باشد."
        if self.delegated_to_id and self.workflow_run_id:
            if self.delegated_to.association_id != self.workflow_run.letter.association_id:
                errors["delegated_to"] = "کارمند مقصد واگذاری باید متعلق به کانون نامه باشد."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("تاریخچه اقدامات گردش کار قابل ویرایش نیست.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("تاریخچه اقدامات گردش کار قابل حذف نیست.")

    def __str__(self):
        return f"{self.get_action_display()} - اجرای {self.workflow_run_id}"
