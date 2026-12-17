from __future__ import annotations

import re
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
import jdatetime
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from .private_storage import PrivateOnlineRequestStorage


def generate_online_request_reference() -> str :
    return f"OR-{timezone.now():%y%m%d}-{uuid.uuid4().hex[:10].upper()}"


def online_request_attachment_upload_to(instance, filename: str) -> str :
    suffix = Path(filename).suffix.lower()[:12]
    return (
        f"online-requests/{instance.online_request.association_id}/"
        f"{instance.online_request.reference_code}/{uuid.uuid4().hex}{suffix}"
    )


class OnlineRequestTemplate(models.Model) :
    """Admin-managed, rule-based template for a lawyer online request."""

    class Category(models.TextChoices) :
        MEMBERSHIP = "membership", "امور عضویت"
        PROFESSIONAL = "professional", "امور حرفه‌ای و پروانه"
        EDUCATION = "education", "امور آموزشی و کارآموزی"
        FINANCIAL = "financial", "امور مالی و تسهیلات"
        ADMINISTRATIVE = "administrative", "امور اداری"
        OTHER = "other", "سایر درخواست‌ها"

    code = models.SlugField(
        max_length = 32,
        unique = True,
        verbose_name = "کد داخلی",
        help_text = "شناسه ثابت انگلیسی؛ پس از ایجاد قابل تغییر نیست.",
    )
    title = models.CharField(max_length = 150, verbose_name = "عنوان درخواست")
    category = models.CharField(
        max_length = 24,
        choices = Category.choices,
        default = Category.OTHER,
        db_index = True,
        verbose_name = "دسته‌بندی",
    )
    description = models.TextField(blank = True, verbose_name = "راهنمای کوتاه برای وکیل")
    default_subject = models.CharField(
        max_length = 300,
        blank = True,
        verbose_name = "موضوع پیش‌فرض",
    )
    body_template = models.TextField(
        blank = True,
        verbose_name = "متن پیش‌فرض HTML",
        help_text = (
            "از توکن‌هایی مانند [[member.full_name]]، [[member.license_number]]، "
            "[[member.national_code]]، [[member.mobile]]، [[today]] و [[field:reason]] استفاده کنید."
        ),
    )
    fields_schema = models.JSONField(
        default = list,
        blank = True,
        verbose_name = "تعریف فیلدهای پویا (JSON)",
        help_text = (
            'آرایه‌ای از فیلدها؛ نمونه: '
            '[{"name":"reason","label":"علت درخواست","type":"textarea","required":true}]'
        ),
    )
    required_documents = models.JSONField(
        default = list,
        blank = True,
        verbose_name = "مدارک موردنیاز (JSON)",
        help_text = 'فهرستی از عنوان مدارک؛ نمونه: ["تصویر کارت عضویت"].',
    )
    is_active = models.BooleanField(default = True, db_index = True, verbose_name = "فعال")
    sort_order = models.PositiveSmallIntegerField(default = 100, db_index = True, verbose_name = "ترتیب نمایش")
    version = models.PositiveIntegerField(default = 1, editable = False, verbose_name = "نسخه قالب")
    created_at = models.DateTimeField(auto_now_add = True, verbose_name = "تاریخ ایجاد")
    updated_at = models.DateTimeField(auto_now = True, verbose_name = "آخرین ویرایش")

    class Meta :
        verbose_name = "قالب درخواست آنلاین"
        verbose_name_plural = "قالب‌های درخواست آنلاین"
        ordering = ("category", "sort_order", "title")
        indexes = [
            models.Index(fields = ("is_active", "category", "sort_order"), name = "onreq_tpl_active_cat_idx"),
        ]

    def clean(self) :
        super().clean()
        errors = {}

        import re
        if self.code and not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", self.code) :
            errors["code"] = "کد باید با حرف انگلیسی کوچک شروع شود و فقط شامل حروف کوچک، عدد و زیرخط باشد."

        if self.is_active and not self.body_template.strip() :
            errors["body_template"] = "برای فعال‌کردن قالب، متن پیش‌فرض را وارد کنید."

        schema = self.fields_schema
        allowed_types = {"text", "textarea", "number", "date", "select", "checkbox"}
        if not isinstance(schema, list) :
            errors["fields_schema"] = "ساختار فیلدهای پویا باید یک آرایه JSON باشد."
        else :
            seen_names = set()
            for index, item in enumerate(schema) :
                prefix = f"fields_schema[{index}]"
                if not isinstance(item, dict) :
                    errors["fields_schema"] = f"عضو {index + 1} باید یک شیء JSON باشد."
                    break
                name = item.get("name")
                label = item.get("label")
                field_type = item.get("type", "text")
                if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name) :
                    errors["fields_schema"] = f"نام فیلد در عضو {index + 1} معتبر نیست."
                    break
                if name in seen_names :
                    errors["fields_schema"] = f"نام فیلد «{name}» تکراری است."
                    break
                seen_names.add(name)
                if not isinstance(label, str) or not label.strip() :
                    errors["fields_schema"] = f"عنوان فیلد {name} الزامی است."
                    break
                if not isinstance(field_type, str) or field_type not in allowed_types :
                    errors["fields_schema"] = f"نوع فیلد {name} پشتیبانی نمی‌شود."
                    break
                if field_type == "select" :
                    options = item.get("options")
                    if not isinstance(options, list) or not options :
                        errors["fields_schema"] = f"برای فیلد انتخابی {name} باید options تعریف شود."
                        break
                    if any(
                            not isinstance(option, dict)
                            or not isinstance(option.get("value"), str)
                            or not isinstance(option.get("label"), str)
                            or not option["value"].strip()
                            or not option["label"].strip()
                            for option in options
                    ) :
                        errors["fields_schema"] = f"گزینه‌های فیلد {name} باید value و label معتبر داشته باشند."
                        break

        documents = self.required_documents
        if not isinstance(documents, list) or any(
                not isinstance(item, str) or not item.strip() for item in documents
        ) :
            errors["required_documents"] = "مدارک موردنیاز باید آرایه‌ای از عنوان‌های متنی باشد."

        if errors :
            raise ValidationError(errors)

    def __str__(self) :
        return self.title


class OnlineRequest(models.Model) :
    """A lawyer-submitted request awaiting Secretariat review."""

    class RequestType(models.TextChoices) :
        INTERNSHIP_LICENSE = "internship_license", "امور پروانه کارآموزی"
        SUPERVISOR = "supervisor", "تعیین یا تغییر سرپرست کارآموز"
        LICENSE_RENEWAL = "license_renewal", "تمدید پروانه وکالت"
        EXAM = "exam", "آزمون و امور امتحانی"
        TRANSFER = "transfer", "انتقال"
        SUSPENSION = "suspension", "تعلیق یا رفع تعلیق"
        LEGAL_AID = "legal_aid", "امور معاضدت قضایی"
        COMPLAINT = "complaint", "شکایت و درخواست رسیدگی"
        ELECTION = "election", "امور انتخابات کانون"
        CERTIFICATE = "certificate", "صدور گواهی و تأییدیه"
        OTHER = "other", "سایر درخواست‌ها"

    class Status(models.TextChoices) :
        SUBMITTED = "submitted", "ارسال‌شده"
        IN_REVIEW = "in_review", "در حال بررسی"
        REGISTERED = "registered", "ثبت‌شده در دبیرخانه"
        REJECTED = "rejected", "ردشده"
        RETURNED = "returned", "عودت برای رفع نقص",
        CLOSED = "closed", "مختومه"

    reference_code = models.CharField(
        max_length = 32,
        unique = True,
        default = generate_online_request_reference,
        editable = False,
        verbose_name = "کد پیگیری",
    )
    association = models.ForeignKey(
        "organizations.Association",
        on_delete = models.PROTECT,
        related_name = "online_requests",
        verbose_name = "کانون",
    )
    member_profile = models.ForeignKey(
        "members.MemberProfile",
        on_delete = models.PROTECT,
        related_name = "secretariat_online_requests",
        verbose_name = "وکیل درخواست‌دهنده",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "assigned_online_requests",
        verbose_name = "مسئول فعلی پذیرش",
    )
    assigned_at = models.DateTimeField(
        null = True,
        blank = True,
        db_index = True,
        verbose_name = "زمان آخرین تخصیص",
    )
    current_unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "routed_online_requests",
        verbose_name = "واحد در حال رسیدگی",
    )
    current_unit_assigned_at = models.DateTimeField(
        null = True,
        blank = True,
        verbose_name = "زمان ارجاع به واحد",
    )

    routed_to_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="routed_online_requests",
        verbose_name="شخص دریافت‌کننده فعلی ارجاع",
    )
    routed_to_appointment = models.ForeignKey(
        "organizations.OrganizationalAppointment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="current_routed_online_requests",
        verbose_name="انتصاب مقصد ریاست",
    )

    return_to_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_requests_waiting_for_report",
        verbose_name="مسئول بازگشت گزارش",
    )
    return_to_appointment = models.ForeignKey(
        "organizations.OrganizationalAppointment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_requests_awaiting_return_report",
        verbose_name="انتصاب مقصد بازگشت گزارش",
    )
    return_to_unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_requests_awaiting_return_report",
        verbose_name="واحد مقصد بازگشت گزارش",
    )
    # HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
    # HMB_ONLINE_REQUEST_ROLE_ROUTING_V1
    request_type = models.CharField(
        max_length = 32,
        choices = RequestType.choices,
        default = RequestType.OTHER,
        db_index = True,
        verbose_name = "نوع درخواست",
    )
    subject = models.CharField(max_length = 300, verbose_name = "موضوع درخواست")
    body_html = models.TextField(verbose_name = "متن درخواست")
    template_version = models.PositiveIntegerField(
        default = 0,
        editable = False,
        verbose_name = "نسخه قالب هنگام ثبت",
    )
    form_data = models.JSONField(
        default = dict,
        blank = True,
        verbose_name = "پاسخ‌های فرم پویا هنگام ثبت",
    )
    status = models.CharField(
        max_length = 12,
        choices = Status.choices,
        default = Status.SUBMITTED,
        db_index = True,
        verbose_name = "وضعیت",
    )
    submitted_at = models.DateTimeField(default = timezone.now, db_index = True, verbose_name = "زمان ارسال")
    updated_at = models.DateTimeField(auto_now = True, verbose_name = "آخرین تغییر")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "reviewed_member_requests",
        verbose_name = "بررسی‌کننده دبیرخانه",
    )
    reviewed_at = models.DateTimeField(null = True, blank = True, verbose_name = "زمان بررسی")
    decision_note = models.TextField(blank = True, verbose_name = "توضیح تصمیم دبیرخانه")
    registered_letter = models.OneToOneField(
        "secretariat.Letter",
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "source_online_request",
        verbose_name = "نامه وارده ایجادشده",
    )
    submitter_ip = models.GenericIPAddressField(null = True, blank = True, verbose_name = "IP ارسال‌کننده")
    submitter_user_agent = models.CharField(max_length = 500, blank = True, verbose_name = "مرورگر ارسال‌کننده")

    class Meta :
        verbose_name = "درخواست آنلاین وکیل"
        verbose_name_plural = "درخواست‌های آنلاین وکلا"
        ordering = ("-submitted_at", "-pk")
        indexes = [
            models.Index(fields = ("association", "status", "submitted_at"), name = "onreq_assoc_status_idx"),
            models.Index(fields = ("member_profile", "status", "submitted_at"), name = "onreq_member_status_idx"),
            # Association-wide queue and individual receptionist queue both
            # sort by the request submission time.
            models.Index(fields = ("association", "-submitted_at", "-id"), name = "onreq_assoc_recent_idx"),
            models.Index(fields = ("assigned_to", "association", "-submitted_at", "-id"), name = "onreq_assign_recent_idx"),
            models.Index(fields = ("current_unit", "status", "-submitted_at"), name = "onreq_unit_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition = (
                        Q(status = "registered", registered_letter__isnull = False)
                        | (~Q(status = "registered") & Q(registered_letter__isnull = True))
                ),
                name = "onreq_registered_letter_consistent",
            ),
            models.CheckConstraint(
                condition = (
                        Q(assigned_to__isnull = True, assigned_at__isnull = True)
                        | Q(assigned_to__isnull = False, assigned_at__isnull = False)
                ),
                name = "onreq_assignment_pair_chk",
            ),
            models.CheckConstraint(
                condition = (
                    Q(current_unit__isnull = True, current_unit_assigned_at__isnull = True)
                    | Q(
                        current_unit__isnull = False,
                        current_unit_assigned_at__isnull = False,
                        assigned_to__isnull = True,
                        assigned_at__isnull = True,
                    )
                ),
                name = "onreq_unit_assignment_pair_chk",
            ),
        ]

    def clean(self) :
        super().clean()
        if self.member_profile_id and not self.member_profile.user_id :
            raise ValidationError({"member_profile" : "پرونده وکیل به حساب کاربری متصل نیست."})
        if self.current_unit_id:
            if self.current_unit.association_id != self.association_id:
                raise ValidationError({"current_unit": "واحد مقصد باید متعلق به همین کانون باشد."})
            if not self.current_unit.is_active or not self.current_unit.is_routable:
                raise ValidationError({"current_unit": "واحد مقصد باید فعال و قابل ارجاع باشد."})
        if bool(self.current_unit_id) != bool(self.current_unit_assigned_at):
            raise ValidationError({"current_unit": "واحد مقصد و زمان ارجاع باید هم‌زمان ثبت شوند."})
        if self.current_unit_id and (self.assigned_to_id or self.assigned_at):
            raise ValidationError({"assigned_to": "درخواست ارجاع‌شده به واحد نباید هم‌زمان در صف مسئول پذیرش باشد."})
        if self.registered_letter_id :
            if self.registered_letter.association_id != self.association_id :
                raise ValidationError({"registered_letter" : "نامه ثبت‌شده متعلق به کانون دیگری است."})
            if self.status != self.Status.REGISTERED :
                raise ValidationError({"status" : "درخواست دارای نامه ثبت‌شده باید وضعیت ثبت‌شده داشته باشد."})
        if self.status == self.Status.REJECTED and not self.decision_note.strip() :
            raise ValidationError({"decision_note" : "علت رد درخواست الزامی است."})

    def save(self, *args, **kwargs) :
        """Persist a stable, human-readable tracking code based on the row PK.

        Existing codes are immutable. The temporary UUID default is retained so
        the first INSERT always satisfies the unique constraint; after the PK is
        allocated, the final code is written with a collision-proof PK suffix.
        """
        is_new = self._state.adding
        if not is_new :
            stored_code = type(self).objects.filter(pk = self.pk).values_list(
                "reference_code", flat = True
            ).first()
            if stored_code is not None and self.reference_code != stored_code :
                raise ValidationError({
                    "reference_code" : "کد پیگیری پس از ثبت درخواست قابل تغییر نیست."
                })

        super().save(*args, **kwargs)

        if is_new :
            submitted_at = self.submitted_at
            if timezone.is_naive(submitted_at) :
                submitted_at = timezone.make_aware(submitted_at, timezone.get_current_timezone())
            jalali_year = jdatetime.datetime.fromgregorian(
                datetime = timezone.localtime(submitted_at)
            ).year
            final_code = f"HMB-{jalali_year:04d}-{self.pk:06d}"
            type(self).objects.filter(pk = self.pk).update(reference_code = final_code)
            self.reference_code = final_code

    def __str__(self) -> str :
        return f"{self.reference_code} - {self.subject}"

    @property
    def request_type_display(self) :
        """Prefer the immutable title captured when a template-backed request was submitted."""
        snapshot = self.form_data if isinstance(self.form_data, dict) else {}
        return snapshot.get("_template_title") or self.get_request_type_display()


class OnlineRequestAttachment(models.Model) :
    online_request = models.ForeignKey(
        OnlineRequest,
        on_delete = models.PROTECT,
        related_name = "attachments",
        verbose_name = "درخواست آنلاین",
    )
    file = models.FileField(
        upload_to = online_request_attachment_upload_to,
        storage = PrivateOnlineRequestStorage(),
        verbose_name = "فایل",
    )
    original_name = models.CharField(max_length = 255, verbose_name = "نام فایل اصلی")
    content_type = models.CharField(max_length = 120, blank = True, verbose_name = "نوع محتوا")
    size = models.PositiveBigIntegerField(default = 0, verbose_name = "حجم فایل")
    sha256 = models.CharField(max_length = 64, blank = True, editable = False, verbose_name = "هش SHA-256")
    uploaded_at = models.DateTimeField(auto_now_add = True, verbose_name = "زمان بارگذاری")

    class Meta :
        verbose_name = "پیوست درخواست آنلاین"
        verbose_name_plural = "پیوست‌های درخواست آنلاین"
        ordering = ("uploaded_at", "pk")

    def __str__(self) -> str :
        return self.original_name


class OnlineRequestEvent(models.Model) :
    class Type(models.TextChoices) :
        SUBMITTED = "submitted", "ارسال درخواست"
        REVIEW_STARTED = "review_started", "شروع بررسی"
        REGISTERED = "registered", "ثبت در دبیرخانه"
        REJECTED = "rejected", "رد درخواست"
        RETURNED = "returned", "عودت برای رفع نقص",
        CORRECTION_SUBMITTED = "correction_submitted", "ارسال پاسخ رفع نقص",
        ATTACHMENT_DOWNLOADED = "attachment_downloaded", "دانلود پیوست"
        ASSIGNMENT_PENDING = "assignment_pending", "در انتظار تعیین مسئول پذیرش"
        ASSIGNED = "assigned", "تخصیص به مسئول پذیرش"
        REASSIGNED = "reassigned", "تغییر مسئول پذیرش"
        ROUTED = "routed", "ارجاع درخواست به مقصد سازمانی"
        INSTRUCTION_ISSUED = "instruction_issued", "صدور دستور رئیس"
        REPORT_SUBMITTED = "report_submitted", "ثبت گزارش کارمند"
        PRESIDENT_DECISION = "president_decision", "تصمیم رئیس کانون"
        CLOSED = "closed", "مختومه‌سازی درخواست"

    online_request = models.ForeignKey(
        OnlineRequest,
        on_delete = models.PROTECT,
        related_name = "events",
        verbose_name = "درخواست آنلاین",
    )
    event_type = models.CharField(max_length = 32, choices = Type.choices, db_index = True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "online_request_events",
    )
    description = models.CharField(max_length = 500, blank = True)
    ip_address = models.GenericIPAddressField(null = True, blank = True)
    user_agent = models.CharField(max_length = 500, blank = True)
    metadata = models.JSONField(default = dict, blank = True)
    occurred_at = models.DateTimeField(auto_now_add = True, db_index = True)

    class Meta :
        verbose_name = "رویداد درخواست آنلاین"
        verbose_name_plural = "سوابق درخواست آنلاین"
        ordering = ("occurred_at", "pk")
        indexes = [
            models.Index(fields = ("online_request", "occurred_at"), name = "onreq_event_req_time_idx"),
            # Supports assignment-pending checks by request and event type.
            models.Index(fields = ("online_request", "event_type"), name = "onreq_evt_req_type_idx"),
        ]

    def save(self, *args, **kwargs) :
        if self.pk :
            raise ValidationError("سوابق درخواست آنلاین قابل ویرایش نیستند؛ رویداد جدید ثبت کنید.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs) :
        raise ValidationError("سوابق درخواست آنلاین قابل حذف نیستند.")


from apps.organizations.models import StaffMembership, UnitAssignment


class OnlineRequestReceptionSetting(models.Model) :
    """
    Defines the fixed online-request receptionist for an association.
    Each association can have only one configured receptionist.
    """

    association = models.OneToOneField(
        "organizations.Association",
        on_delete = models.PROTECT,
        related_name = "online_request_reception_setting",
        verbose_name = "کانون",
    )

    receptionist = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        related_name = "online_request_reception_settings",
        verbose_name = "مسئول پذیرش درخواست آنلاین",
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.SET_NULL,
        null = True,
        blank = True,
        related_name = "updated_online_request_reception_settings",
        verbose_name = "آخرین ویرایش‌کننده",
    )

    updated_at = models.DateTimeField(
        auto_now = True,
        verbose_name = "زمان آخرین تغییر",
    )

    class Meta :
        verbose_name = "تنظیم مسئول پذیرش درخواست آنلاین"
        verbose_name_plural = "تنظیمات مسئولان پذیرش درخواست آنلاین"

    def clean(self) :
        super().clean()

        if not self.association_id or not self.receptionist_id :
            return

        if not self.receptionist.is_active :
            raise ValidationError({
                "receptionist" : "حساب کارمند انتخاب‌شده فعال نیست."
            })

        from .access import active_online_request_reception_assignments

        has_secretariat_assignment = (
            active_online_request_reception_assignments(
                self.receptionist,
                association_id=self.association_id,
            ).exists()
        )

        if not has_secretariat_assignment :
            raise ValidationError({
                "receptionist" : (
                    "کارمند انتخاب‌شده باید عضویت فعال و انتساب فعال "
                    "در واحد دبیرخانه همین کانون داشته باشد."
                )
            })

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        previous_values = None
        if not is_new:
            previous_values = (
                type(self).objects.filter(pk=self.pk)
                .values("association_id", "receptionist_id")
                .first()
            )

        self.full_clean()
        result = super().save(*args, **kwargs)

        changed_assignment = (
            is_new
            or previous_values is None
            or previous_values["association_id"] != self.association_id
            or previous_values["receptionist_id"] != self.receptionist_id
        )
        if changed_assignment:
            association_ids = {self.association_id}
            if previous_values is not None:
                association_ids.add(previous_values["association_id"])
            actor = self.updated_by if self.updated_by_id else None

            def synchronize_open_requests():
                from .online_request_assignment_services import (
                    sync_open_online_requests_for_association,
                )
                for association_id in sorted(association_ids):
                    sync_open_online_requests_for_association(
                        association_id,
                        actor=actor,
                    )

            transaction.on_commit(synchronize_open_requests)

        return result

    def delete(self, *args, **kwargs):
        association_id = self.association_id
        result = super().delete(*args, **kwargs)

        def synchronize_open_requests():
            from .online_request_assignment_services import (
                sync_open_online_requests_for_association,
            )
            sync_open_online_requests_for_association(
                association_id,
                actor=None,
            )

        transaction.on_commit(synchronize_open_requests)
        return result

    def __str__(self) :
        return (
            f"تنظیم پذیرش کانون {self.association_id} "
            f"- کارمند {self.receptionist_id}"
        )


class OnlineRequestActionQuerySet(models.QuerySet):
    """Block bulk mutation paths that would bypass model-level immutability."""

    def update(self, **kwargs):
        raise ValidationError("سوابق اقدامات درخواست قابل ویرایش نیستند؛ اقدام جدید ثبت کنید.")

    def delete(self):
        raise ValidationError("سوابق اقدامات درخواست قابل حذف نیستند.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("ویرایش گروهی سوابق اقدامات مجاز نیست.")

    def bulk_create(self, objs, **kwargs):
        raise ValidationError("ایجاد گروهی اقدامات بدون اعتبارسنجی مجاز نیست.")


class OnlineRequestActionManager(models.Manager.from_queryset(OnlineRequestActionQuerySet)):
    pass


class OnlineRequestAction(models.Model):
    """Append-only operational instruction, report or President decision."""

    class Type(models.TextChoices):
        INSTRUCTION = "instruction", "دستور رئیس کانون"
        EMPLOYEE_REPORT = "employee_report", "گزارش اقدام کارمند"
        PRESIDENT_DECISION = "president_decision", "تصمیم رئیس کانون"

    class Decision(models.TextChoices):
        SEND_TO_SECRETARIAT = "send_to_secretariat", "تأیید و ارسال به دبیرخانه برای ثبت رسمی"
        CLOSE = "close", "مختومه‌سازی"
        REJECT = "reject", "رد نهایی"
        RETURN_FOR_CORRECTION = "return_for_correction", "عودت برای رفع نقص وکیل"

    online_request = models.ForeignKey(
        "secretariat.OnlineRequest",
        on_delete=models.PROTECT,
        related_name="actions",
        verbose_name="درخواست آنلاین",
    )
    action_type = models.CharField(max_length=24, choices=Type.choices, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="online_request_actions",
        verbose_name="اقدام‌کننده",
    )
    actor_appointment = models.ForeignKey(
        "organizations.OrganizationalAppointment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_request_actions_as_actor",
        verbose_name="انتصاب اقدام‌کننده",
    )
    actor_assignment = models.ForeignKey(
        "organizations.UnitAssignment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_request_actions_as_actor",
        verbose_name="انتساب سازمانی اقدام‌کننده",
    )
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="received_online_request_actions",
        verbose_name="دریافت‌کننده اقدام",
    )
    recipient_appointment = models.ForeignKey(
        "organizations.OrganizationalAppointment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_request_actions_as_recipient",
        verbose_name="انتصاب دریافت‌کننده",
    )
    recipient_assignment = models.ForeignKey(
        "organizations.UnitAssignment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_request_actions_as_recipient",
        verbose_name="انتساب سازمانی دریافت‌کننده",
    )
    parent_action = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="responses",
        verbose_name="اقدام مبنا",
    )
    decision = models.CharField(
        max_length=32,
        choices=Decision.choices,
        blank=True,
        default="",
        verbose_name="نوع تصمیم",
    )
    body = models.TextField(blank=True, verbose_name="متن دستور، گزارش یا تصمیم")
    metadata = models.JSONField(default=dict, blank=True, verbose_name="فراداده")
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="زمان اقدام")

    objects = OnlineRequestActionManager()

    class Meta:
        verbose_name = "اقدام گردش درخواست آنلاین"
        verbose_name_plural = "اقدامات گردش درخواست آنلاین"
        ordering = ("occurred_at", "pk")
        indexes = [
            models.Index(fields=("online_request", "occurred_at"), name="onreq_action_req_time_idx"),
            models.Index(fields=("online_request", "action_type"), name="onreq_action_req_type_idx"),
        ]

    def clean(self):
        super().clean()
        if self.parent_action_id:
            if self.parent_action.online_request_id != self.online_request_id:
                raise ValidationError({"parent_action": "اقدام مبنا باید متعلق به همین درخواست باشد."})
            if self.action_type != self.Type.EMPLOYEE_REPORT or self.parent_action.action_type != self.Type.INSTRUCTION:
                raise ValidationError({"parent_action": "فقط گزارش کارمند می‌تواند پاسخ یک دستور باشد."})
            if self.parent_action.recipient_user_id != self.actor_id:
                raise ValidationError({"parent_action": "گزارش باید توسط دریافت‌کننده همان دستور ثبت شود."})
        if self.actor_assignment_id and self.actor_assignment.membership.user_id != self.actor_id:
            raise ValidationError({"actor_assignment": "انتساب سازمانی باید متعلق به اقدام‌کننده باشد."})
        if self.actor_appointment_id:
            appointment_user_id = getattr(
                getattr(self.actor_appointment, "member_association_membership", None),
                "member_profile", None,
            )
            appointment_user_id = getattr(appointment_user_id, "user_id", None)
            if appointment_user_id != self.actor_id:
                raise ValidationError({"actor_appointment": "انتصاب باید متعلق به رئیس اقدام‌کننده باشد."})
        if self.recipient_assignment_id and self.recipient_assignment.membership.user_id != self.recipient_user_id:
            raise ValidationError({"recipient_assignment": "انتساب مقصد با شخص دریافت‌کننده یکسان نیست."})
        if self.recipient_appointment_id:
            recipient_profile = getattr(
                getattr(self.recipient_appointment, "member_association_membership", None),
                "member_profile", None,
            )
            if getattr(recipient_profile, "user_id", None) != self.recipient_user_id:
                raise ValidationError({"recipient_appointment": "انتصاب مقصد با شخص دریافت‌کننده یکسان نیست."})
        if self.action_type == self.Type.INSTRUCTION and (
            not self.recipient_user_id or not self.recipient_assignment_id or not self.actor_appointment_id
        ):
            raise ValidationError({"recipient_user": "دستور رئیس باید به کارمند دارای انتساب فعال ارجاع شود."})
        if self.action_type == self.Type.EMPLOYEE_REPORT and (not self.recipient_user_id or not self.actor_assignment_id):
            raise ValidationError({"recipient_user": "مقصد بازگشت گزارش یا انتساب کارمند مشخص نیست."})
        if self.action_type == self.Type.PRESIDENT_DECISION and (not self.decision or not self.actor_appointment_id):
            raise ValidationError({"decision": "نوع تصمیم و انتصاب فعال رئیس الزامی است."})
        if self.body and len(self.body) > 10000:
            raise ValidationError({"body": "متن اقدام نمی‌تواند بیش از ۱۰۰۰۰ نویسه باشد."})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("سوابق اقدامات درخواست قابل ویرایش نیستند؛ اقدام جدید ثبت کنید.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("سوابق اقدامات درخواست قابل حذف نیستند.")

    def __str__(self):
        return f"{self.get_action_type_display()} - {self.online_request_id}"


# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
