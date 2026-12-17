from pathlib import Path
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.organizations.models import Association, OrganizationalUnit
from .private_storage import PrivateOnlineRequestStorage
from .normalization import (
    clean_registration_number_display,
    normalize_registration_number,
)


def letterhead_asset_upload_to(instance, filename):
    """Use unpredictable immutable asset names so replacing settings never overwrites history."""
    suffix = Path(filename).suffix.lower()[:10]
    return f"letterhead/{instance.association_id}/{uuid.uuid4().hex}{suffix}"


def letter_signature_snapshot_upload_to(instance, filename):
    suffix = Path(filename).suffix.lower()[:10]
    return f"letterhead-snapshots/{instance.association_id}/{uuid.uuid4().hex}{suffix}"


def letter_attachment_upload_to(instance, filename) :
    """Store attachments under a non-user-controlled, unique filename."""
    suffix = Path(filename).suffix.lower()[:20]
    return (
        f"letters/{instance.letter.association_id}/"
        f"{instance.letter_id}/{uuid.uuid4().hex}{suffix}"
    )


class Letter(models.Model) :
    """A correspondence record; recipient-specific state lives in Delivery."""

    class Direction(models.TextChoices) :
        INCOMING = "incoming", "وارده"
        OUTGOING = "outgoing", "صادره"
        INTERNAL = "internal", "داخلی"

    class Status(models.TextChoices) :
        DRAFT = "draft", "پیش‌نویس"
        REGISTERED = "registered", "ثبت‌شده"
        ARCHIVED = "archived", "بایگانی‌شده"
        CANCELED = "canceled", "لغوشده"

    class Priority(models.TextChoices) :
        NORMAL = "normal", "عادی"
        URGENT = "urgent", "فوری"
        IMMEDIATE = "immediate", "آنی"

    class DispatchMethod(models.TextChoices) :
        POSTAL = "postal", "پست"
        COURIER = "courier", "پیک"
        HAND_DELIVERY = "hand_delivery", "تحویل حضوری"
        EMAIL = "email", "رایانامه"
        FAX = "fax", "فکس"
        OTHER = "other", "سایر"

    class Confidentiality(models.TextChoices) :
        UNIT = "unit", "عادی؛ قابل مشاهده برای کارکنان واحد"
        CONFIDENTIAL = "confidential", "محرمانه؛ ویژه مسئول واحد و گیرنده مشخص"

    association = models.ForeignKey(
        Association,
        on_delete = models.PROTECT,
        related_name = "letters",
        verbose_name = "کانون",
    )
    direction = models.CharField(
        max_length = 10,
        choices = Direction.choices,
        default = Direction.INCOMING,
        db_index = True,
        verbose_name = "نوع نامه",
    )
    status = models.CharField(
        max_length = 12,
        choices = Status.choices,
        default = Status.DRAFT,
        db_index = True,
        verbose_name = "وضعیت",
    )
    priority = models.CharField(
        max_length = 10,
        choices = Priority.choices,
        default = Priority.NORMAL,
        db_index = True,
        verbose_name = "اولویت",
    )
    confidentiality = models.CharField(
        max_length = 15,
        choices = Confidentiality.choices,
        default = Confidentiality.UNIT,
        db_index = True,
        verbose_name = "سطح محرمانگی",
        help_text = "نامه محرمانه فقط برای مسئول واحد و کارمند مشخص‌شده قابل مشاهده است.",
    )
    registration_number = models.CharField(
        max_length = 50,
        blank = True,
        verbose_name = "شماره ثبت دبیرخانه",
    )
    registration_number_normalized = models.CharField(
        max_length = 50,
        blank = True,
        default = "",
        editable = False,
        verbose_name = "کلید استاندارد شماره ثبت",
    )
    subject = models.CharField(max_length = 300, verbose_name = "موضوع")
    body = models.TextField(blank = True, verbose_name = "متن نامه")

    sender_name = models.CharField(
        max_length = 250,
        blank = True,
        verbose_name = "فرستنده بیرونی",
    )
    sender_reference_number = models.CharField(
        max_length = 100,
        blank = True,
        verbose_name = "شماره نامه مرجع",
    )
    sender_date = models.DateField(
        null = True,
        blank = True,
        verbose_name = "تاریخ نامه مرجع",
    )
    origin_unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "originated_letters",
        verbose_name = "واحد صادرکننده داخلی",
    )

    recipient_name = models.CharField(
        max_length = 250, blank = True, verbose_name = "نام شخص گیرنده"
    )
    recipient_organization = models.CharField(
        max_length = 250, blank = True, verbose_name = "سازمان گیرنده"
    )
    recipient_department = models.CharField(
        max_length = 250, blank = True, verbose_name = "واحد / بخش مخاطب"
    )
    recipient_address = models.TextField(blank = True, verbose_name = "نشانی گیرنده")
    recipient_title = models.CharField(
        max_length=250, blank=True, verbose_name="عنوان / خطاب گیرنده"
    )
    issue_date = models.DateField(
        null=True, blank=True, verbose_name="تاریخ صدور نامه"
    )
    beneficiary_name = models.CharField(
        max_length=250, blank=True, verbose_name="ذی‌نفع / وکیل مرتبط"
    )
    beneficiary_license_number = models.CharField(
        max_length=64, blank=True, verbose_name="شماره پروانه / پرونده ذی‌نفع"
    )
    signatory_name = models.CharField(
        max_length=250, blank=True, verbose_name="نام امضاکننده مجاز"
    )
    signatory_title = models.CharField(
        max_length=250, blank=True, verbose_name="سمت امضاکننده"
    )
    # Immutable references to the official identity assets used at registration.
    president_signature_snapshot = models.FileField(
        storage=PrivateOnlineRequestStorage(), upload_to=letter_signature_snapshot_upload_to,
        blank=True, max_length=500, verbose_name="نسخه تاریخی امضای رئیس",
    )
    president_seal_snapshot = models.FileField(
        storage=PrivateOnlineRequestStorage(), upload_to=letter_signature_snapshot_upload_to,
        blank=True, max_length=500, verbose_name="نسخه تاریخی مهر کانون",
    )
    archived_at = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="زمان بایگانی نهایی",
    )
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="archived_secretariat_letters", verbose_name="بایگانی‌کننده",
    )
    registry_note = models.TextField(
        blank=True, verbose_name="یادداشت داخلی دبیرخانه"
    )
    dispatch_date = models.DateField(
        null = True, blank = True, db_index = True, verbose_name = "تاریخ ارسال"
    )
    dispatch_method = models.CharField(
        max_length = 20, blank = True, default = "", choices = DispatchMethod.choices,
        verbose_name = "روش ارسال",
    )
    dispatch_tracking_number = models.CharField(
        max_length = 100, blank = True, verbose_name = "شماره پیگیری ارسال"
    )
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "dispatched_secretariat_letters",
        verbose_name = "ثبت‌کننده ارسال",
    )

    previous_letter = models.ForeignKey(
        "self",
        on_delete = models.SET_NULL,
        null = True,
        blank = True,
        related_name = "follow_up_letters",
        verbose_name = "پیروی نامه",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        related_name = "created_secretariat_letters",
        verbose_name = "ایجادکننده",
    )
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "registered_secretariat_letters",
        verbose_name = "ثبت‌کننده دبیرخانه",
    )
    registered_at = models.DateTimeField(
        null = True,
        blank = True,
        verbose_name = "زمان ثبت دبیرخانه",
    )
    created_at = models.DateTimeField(auto_now_add = True, verbose_name = "تاریخ ایجاد")
    updated_at = models.DateTimeField(auto_now = True, verbose_name = "آخرین ویرایش")

    class Meta :
        verbose_name = "نامه"
        verbose_name_plural = "نامه‌ها"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields = ("association", "direction", "registration_number"),
                condition = ~Q(registration_number = ""),
                name = "sec_letter_reg_no_unique",
            ),
            models.UniqueConstraint(
                fields = ("association", "direction", "registration_number_normalized"),
                condition = ~Q(registration_number_normalized = ""),
                name = "sec_letter_reg_norm_unique",
            ),
        ]
        indexes = [
            models.Index(fields = ("association", "direction", "status"), name = "sec_letter_scope_idx"),
            models.Index(fields = ("association", "created_at"), name = "sec_letter_created_idx"),
            models.Index(fields = ("association", "direction", "registered_at"), name = "sec_letter_reg_list_idx"),
        ]

    def clean(self) :
        super().clean()
        self.registration_number = clean_registration_number_display(self.registration_number)
        self.registration_number_normalized = normalize_registration_number(self.registration_number)
        errors = {}
        if len(self.registration_number_normalized) > 50 :
            errors["registration_number"] = "شماره ثبت پس از استانداردسازی نباید بیش از ۵۰ نویسه باشد."

        if self.origin_unit_id and self.association_id :
            if self.origin_unit.association_id != self.association_id :
                errors["origin_unit"] = "واحد صادرکننده باید متعلق به همین کانون باشد."

        if self.status in (self.Status.REGISTERED, self.Status.ARCHIVED) :
            if not self.registration_number :
                errors["registration_number"] = "برای نامه ثبت‌شده، شماره ثبت الزامی است."
            if not self.registered_by_id :
                errors["registered_by"] = "ثبت‌کننده دبیرخانه مشخص نشده است."
            if not self.registered_at :
                errors["registered_at"] = "زمان ثبت دبیرخانه مشخص نشده است."

        if self.direction in (self.Direction.OUTGOING, self.Direction.INTERNAL) :
            if self.status in (self.Status.REGISTERED, self.Status.ARCHIVED) and not self.origin_unit_id :
                errors["origin_unit"] = "برای نامه صادره یا داخلی، واحد صادرکننده الزامی است."

        has_dispatch_metadata = bool(
            self.dispatch_method
            or self.dispatch_tracking_number
            or self.dispatched_by_id
        )
        has_external_recipient = bool(
            self.recipient_name.strip()
            or self.recipient_organization.strip()
            or self.recipient_department.strip()
            or self.recipient_address.strip()
        )
        if self.direction != self.Direction.OUTGOING and has_external_recipient :
            errors["recipient_organization"] = "مشخصات گیرنده بیرونی فقط برای نامه صادره مجاز است."
        has_outgoing_metadata = bool(
            self.recipient_title.strip()
            or self.issue_date
            or self.beneficiary_name.strip()
            or self.beneficiary_license_number.strip()
            or self.signatory_name.strip()
            or self.signatory_title.strip()
            or self.registry_note.strip()
        )
        if self.direction != self.Direction.OUTGOING and has_outgoing_metadata:
            errors["direction"] = "اطلاعات صدور و ذی‌نفع فقط برای نامه صادره مجاز است."
        if self.dispatch_date is None and has_dispatch_metadata :
            errors["dispatch_date"] = "اطلاعات روش ارسال، پیگیری و ثبت‌کننده باید همراه تاریخ ارسال ثبت شود."
        if self.dispatch_date is not None :
            if self.direction != self.Direction.OUTGOING :
                errors["dispatch_date"] = "اطلاعات ارسال خارجی فقط برای نامه صادره مجاز است."
            if not (self.recipient_name.strip() or self.recipient_organization.strip()) :
                errors["recipient_organization"] = "برای ثبت ارسال، شخص یا سازمان گیرنده الزامی است."
            if not self.dispatch_method :
                errors["dispatch_method"] = "روش ارسال مشخص نشده است."
            if not self.dispatched_by_id :
                errors["dispatched_by"] = "ثبت‌کننده ارسال مشخص نشده است."
            if self.status not in (self.Status.REGISTERED, self.Status.ARCHIVED) :
                errors["dispatch_date"] = "ارسال فقط پس از ثبت نامه در دبیرخانه مجاز است."

        if self.direction == self.Direction.INCOMING :
            if self.status in (self.Status.REGISTERED, self.Status.ARCHIVED) and not self.sender_name :
                errors["sender_name"] = "نام مرجع یا فرستنده نامه وارده الزامی است."

        if self.previous_letter_id :
            previous = self.previous_letter
            if self.pk is not None and previous.pk == self.pk :
                errors["previous_letter"] = "یک نامه نمی‌تواند سابقه خودش باشد."
            elif previous.association_id != self.association_id :
                errors["previous_letter"] = "نامه پیروی باید متعلق به همین کانون باشد."
            elif previous.direction not in (self.Direction.INCOMING, self.Direction.OUTGOING) :
                errors["previous_letter"] = "سابقه باید از دفتر وارده یا صادره انتخاب شود."
            elif previous.status not in (self.Status.REGISTERED,
                                         self.Status.ARCHIVED) or not previous.registered_at or not previous.registration_number :
                errors["previous_letter"] = "فقط نامه ثبت‌شده یا بایگانی‌شده می‌تواند سابقه باشد."
        if errors :
            raise ValidationError(errors)

    def save(self, *args, **kwargs) :
        # Preserve the visible number while maintaining its canonical key,
        # even when a caller persists the model without calling full_clean().
        # The normalized DB unique constraint protects concurrent equivalent values.
        self.registration_number = clean_registration_number_display(self.registration_number)
        self.registration_number_normalized = normalize_registration_number(self.registration_number)
        if len(self.registration_number_normalized) > 50 :
            raise ValidationError({
                "registration_number" : "شماره ثبت پس از استانداردسازی نباید بیش از ۵۰ نویسه باشد."
            })
        update_fields = kwargs.get("update_fields")
        if (
                update_fields is not None
                and "registration_number" in update_fields
                and "registration_number_normalized" not in update_fields
        ) :
            kwargs["update_fields"] = tuple(update_fields) + ("registration_number_normalized",)
        super().save(*args, **kwargs)

    def __str__(self) :
        return self.registration_number or self.subject

class AssociationLetterheadSettings(models.Model):
    """Current official signature/stamp assets; letters keep immutable file-name snapshots."""
    association = models.OneToOneField(
        Association, on_delete=models.PROTECT, related_name="letterhead_settings",
        verbose_name="کانون",
    )
    president_name = models.CharField(max_length=250, verbose_name="نام رئیس کانون")
    president_title = models.CharField(
        max_length=250, default="رئیس کانون وکلای دادگستری استان همدان",
        verbose_name="عنوان سمت رئیس",
    )
    signature_image = models.FileField(
        storage=PrivateOnlineRequestStorage(), upload_to=letterhead_asset_upload_to,
        blank=True, max_length=500, verbose_name="تصویر امضای رسمی رئیس",
    )
    seal_image = models.FileField(
        storage=PrivateOnlineRequestStorage(), upload_to=letterhead_asset_upload_to,
        blank=True, max_length=500, verbose_name="تصویر مهر کانون",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="updated_letterhead_settings", verbose_name="آخرین ویرایش‌کننده",
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name="آخرین ویرایش")

    class Meta:
        verbose_name = "تنظیمات سربرگ و امضای رسمی"
        verbose_name_plural = "تنظیمات سربرگ و امضای رسمی"

    def clean(self):
        super().clean()
        errors = {}
        if not (self.president_name or "").strip():
            errors["president_name"] = "نام رئیس کانون الزامی است."
        if not (self.president_title or "").strip():
            errors["president_title"] = "عنوان سمت رئیس الزامی است."
        if not self.signature_image and not self.seal_image:
            errors["signature_image"] = "حداقل تصویر امضای رئیس یا مهر کانون باید ثبت شود."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"سربرگ رسمی {self.association}"


class LetterCancellation(models.Model):
    """
    Immutable official cancellation record for a registered letter.
    """

    class PreviousStatus(models.TextChoices):
        REGISTERED = Letter.Status.REGISTERED, "ثبت‌شده"
        ARCHIVED = Letter.Status.ARCHIVED, "بایگانی‌شده"

    letter = models.OneToOneField(
        Letter,
        on_delete=models.PROTECT,
        related_name="cancellation",
        verbose_name="نامه",
    )

    reason = models.TextField(
        verbose_name="علت ابطال",
    )

    previous_status = models.CharField(
        max_length=12,
        choices=PreviousStatus.choices,
        verbose_name="وضعیت نامه پیش از ابطال",
    )

    canceled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="canceled_secretariat_letters",
        verbose_name="ابطال‌کننده",
    )

    canceled_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name="زمان ابطال",
    )

    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name="نشانی IP",
    )

    user_agent = models.CharField(
        max_length=500,
        blank=True,
        default="",
        verbose_name="مرورگر و دستگاه",
    )

    class Meta:
        verbose_name = "سابقه ابطال نامه"
        verbose_name_plural = "سوابق ابطال نامه"
        ordering = ("-canceled_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=~Q(reason=""),
                name="sec_letter_cancel_reason_nonempty",
            ),
        ]

    def clean(self):
        super().clean()

        self.reason = (self.reason or "").strip()

        if not self.reason:
            raise ValidationError({
                "reason": "ثبت علت ابطال الزامی است."
            })

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(
                "سابقه ابطال نامه قابل ویرایش نیست."
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            "سابقه ابطال نامه قابل حذف نیست."
        )

    def __str__(self):
        return f"ابطال نامه {self.letter.registration_number}"
# SECRETARIAT_AUTO_REGISTRY_V4
class LetterRegistryCounter(models.Model) :
    """Atomic yearly sequence for each association and correspondence register."""

    association = models.ForeignKey(
        Association,
        on_delete = models.PROTECT,
        related_name = "secretariat_registry_counters",
    )
    direction = models.CharField(max_length = 10, choices = Letter.Direction.choices)
    jalali_year = models.PositiveSmallIntegerField()
    last_number = models.PositiveIntegerField(default = 0)
    updated_at = models.DateTimeField(auto_now = True)

    class Meta :
        constraints = [
            models.UniqueConstraint(
                fields = ("association", "direction", "jalali_year"),
                name = "sec_reg_counter_unique",
            ),
        ]
        ordering = ("association_id", "direction", "jalali_year")


class LetterAttachment(models.Model) :
    """A file belonging to a letter; integrity metadata is filled by upload service."""

    letter = models.ForeignKey(
        Letter,
        on_delete = models.PROTECT,
        related_name = "attachments",
        verbose_name = "نامه",
    )
    file = models.FileField(
        upload_to = letter_attachment_upload_to,
        storage = PrivateOnlineRequestStorage(),
        verbose_name = "فایل",
    )
    original_name = models.CharField(max_length = 255, verbose_name = "نام فایل اصلی")
    content_type = models.CharField(max_length = 120, blank = True, verbose_name = "نوع محتوا")
    size = models.PositiveBigIntegerField(default = 0, verbose_name = "حجم فایل")
    sha256 = models.CharField(max_length = 64, blank = True, editable = False, verbose_name = "هش SHA-256")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        related_name = "uploaded_secretariat_attachments",
        verbose_name = "بارگذاری‌کننده",
    )
    uploaded_at = models.DateTimeField(auto_now_add = True, verbose_name = "زمان بارگذاری")

    class Meta :
        verbose_name = "پیوست نامه"
        verbose_name_plural = "پیوست‌های نامه"
        ordering = ("uploaded_at", "pk")

    def __str__(self) :
        return self.original_name


class Delivery(models.Model) :
    """One delivery to exactly one organizational unit OR one individual user."""

    class Status(models.TextChoices) :
        PENDING = "pending", "در انتظار دریافت"
        RECEIVED = "received", "دریافت‌شده"
        READ = "read", "مشاهده‌شده"
        IN_PROGRESS = "in_progress", "در حال اقدام"
        FORWARDED = "forwarded", "ارجاع‌شده"
        COMPLETED = "completed", "مختومه"
        RETURNED = "returned", "عودت‌شده"
        CANCELED = "canceled", "لغوشده"

    letter = models.ForeignKey(
        Letter,
        on_delete = models.PROTECT,
        related_name = "deliveries",
        verbose_name = "نامه",
    )
    parent_delivery = models.ForeignKey(
        "self",
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "child_deliveries",
        verbose_name = "ارجاع مبنا",
    )
    recipient_unit = models.ForeignKey(
        OrganizationalUnit,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "received_deliveries",
        verbose_name = "واحد گیرنده",
    )
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "received_secretariat_deliveries",
        verbose_name = "کاربر گیرنده",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        related_name = "created_secretariat_deliveries",
        verbose_name = "ارجاع‌دهنده",
    )
    status = models.CharField(
        max_length = 12,
        choices = Status.choices,
        default = Status.PENDING,
        db_index = True,
        verbose_name = "وضعیت تحویل",
    )
    internal_note = models.TextField(blank = True, verbose_name = "توضیح ارجاع")
    sent_at = models.DateTimeField(auto_now_add = True, verbose_name = "زمان ارجاع")
    received_at = models.DateTimeField(null = True, blank = True, verbose_name = "زمان دریافت")
    read_at = models.DateTimeField(null = True, blank = True, verbose_name = "زمان مشاهده")
    completed_at = models.DateTimeField(null = True, blank = True, verbose_name = "زمان مختومه‌شدن")

    class Meta :
        verbose_name = "تحویل نامه"
        verbose_name_plural = "تحویل نامه‌ها"
        ordering = ("-sent_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition = (
                        Q(recipient_unit__isnull = False, recipient_user__isnull = True)
                        | Q(recipient_unit__isnull = True, recipient_user__isnull = False)
                ),
                name = "sec_delivery_one_rcpt",
            ),
        ]
        indexes = [
            models.Index(fields = ("recipient_unit", "status", "sent_at"), name = "sec_delivery_unit_box_idx"),
            models.Index(fields = ("recipient_user", "status", "sent_at"), name = "sec_delivery_user_box_idx"),
            # Match the unit action-inbox ordering when status is not constrained.
            models.Index(fields = ("recipient_unit", "-sent_at", "-id"), name = "sec_del_unit_sort_idx"),
        ]

    def clean(self) :
        super().clean()
        errors = {}

        if bool(self.recipient_unit_id) == bool(self.recipient_user_id) :
            errors["recipient_unit"] = "باید دقیقاً یک گیرنده از نوع واحد یا کاربر تعیین شود."

        if self.recipient_unit_id and self.letter_id :
            if self.recipient_unit.association_id != self.letter.association_id :
                errors["recipient_unit"] = "واحد گیرنده باید متعلق به کانون نامه باشد."

        if self.parent_delivery_id and self.letter_id :
            if self.parent_delivery.letter_id != self.letter_id :
                errors["parent_delivery"] = "ارجاع مبنا باید مربوط به همین نامه باشد."

        if errors :
            raise ValidationError(errors)

    def __str__(self) :
        target = self.recipient_unit or self.recipient_user
        return f"{self.letter} → {target}"


class DeliveryEvent(models.Model) :
    """Append-only history for actions performed on a particular delivery."""

    class Type(models.TextChoices) :
        CREATED = "created", "ایجاد ارجاع"
        REGISTERED = "registered", "ثبت در دبیرخانه"
        RECEIVED = "received", "دریافت"
        VIEWED = "viewed", "مشاهده"
        ATTACHMENT_DOWNLOADED = "attachment_downloaded", "دانلود پیوست"
        ASSIGNED = "assigned", "تخصیص به کارمند"
        FORWARDED = "forwarded", "ارجاع مجدد"
        IN_PROGRESS = "in_progress", "شروع رسیدگی"
        COMPLETED = "completed", "اتمام اقدام"
        ARCHIVED = "archived", "بایگانی نهایی نامه"
        REOPENED = "reopened", "بازگشایی از بایگانی"
        RETURNED = "returned", "عودت"
        CANCELED = "canceled", "لغو"
        NOTE_ADDED = "note_added", "ثبت توضیح"
        CONTENT_UPDATED = "content_updated", "ویرایش متن نامه"

    delivery = models.ForeignKey(
        Delivery,
        on_delete = models.PROTECT,
        related_name = "events",
        verbose_name = "تحویل نامه",
    )
    event_type = models.CharField(
        max_length = 30,
        choices = Type.choices,
        db_index = True,
        verbose_name = "نوع رویداد",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.PROTECT,
        null = True,
        blank = True,
        related_name = "secretariat_delivery_events",
        verbose_name = "عامل رویداد",
    )
    description = models.TextField(blank = True, verbose_name = "شرح رویداد")
    ip_address = models.GenericIPAddressField(
        null = True,
        blank = True,
        verbose_name = "نشانی IP",
    )
    user_agent = models.CharField(
        max_length = 500,
        blank = True,
        verbose_name = "مرورگر و دستگاه",
    )
    metadata = models.JSONField(default = dict, blank = True, verbose_name = "اطلاعات تکمیلی")
    occurred_at = models.DateTimeField(
        auto_now_add = True,
        db_index = True,
        verbose_name = "زمان رویداد",
    )

    class Meta :
        verbose_name = "رویداد گردش نامه"
        verbose_name_plural = "رویدادهای گردش نامه"
        ordering = ("occurred_at", "pk")

    def save(self, *args, **kwargs) :
        if not self._state.adding :
            raise ValidationError("رویدادهای گردش نامه قابل ویرایش نیستند.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs) :
        raise ValidationError("رویدادهای گردش نامه قابل حذف نیستند.")

    def __str__(self) :
        return f"{self.get_event_type_display()} - {self.delivery_id}"


# Online requests submitted by members
from .online_request_models import (
    OnlineRequestTemplate,
    OnlineRequest,
    OnlineRequestAttachment,
    OnlineRequestEvent,
    OnlineRequestAction,
)

# Staff notifications for online-request events.
from .notification_models import SecretariatNotification  # noqa: F401
from . import notification_signals  # noqa: F401

# Register versioned secretariat workflow models with Django.
from .online_request_models import (
    OnlineRequestTemplate,
    OnlineRequest,
    OnlineRequestAttachment,
    OnlineRequestEvent,
    OnlineRequestAction,
    OnlineRequestReceptionSetting,
)

from .sms_outbox_models import OnlineRequestTrackingSMSOutbox  # noqa: F401


# Durable outbox for rejected online-request notifications.
from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox  # noqa: F401


# HMB_PWA_MODELS_V1
from .pwa_models import StaffDeliveryNotification, WebPushSubscription, WebPushOutbox  # noqa: F401
from . import notification_pwa_signals  # noqa: F401


# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1
from .online_request_returned_sms_outbox_models import OnlineRequestReturnedSMSOutbox  # noqa: F401

# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
