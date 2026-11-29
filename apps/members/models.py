from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .private_storage import (
    PrivateMemberProfileStorage,
    member_profile_photo_upload_to,
)

from .utils import (
    normalize_national_code,
    validate_national_code,
    normalize_case_number,
)


class MemberProfile(models.Model):

    class MemberType(models.TextChoices):
        LAWYER = "lawyer", "وکیل"
        TRAINEE = "trainee", "کارآموز"

    class MembershipStatus(models.TextChoices):
        ACTIVE = "active", "فعال"
        INACTIVE = "inactive", "غیرفعال"
        SUSPENDED = "suspended", "تعلیق‌شده"

    class MaritalStatus(models.TextChoices):
        SINGLE = "single", "مجرد"
        MARRIED = "married", "متأهل"
        DIVORCED = "divorced", "طلاق‌گرفته"
        WIDOWED = "widowed", "همسر فوت‌شده"
    # ارتباط با حساب کاربری
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="member_profile",
        verbose_name="حساب کاربری",
    )
    # اطلاعات هویتی مستقل عضو
    first_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name="نام",
    )

    last_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name="نام خانوادگی",
    )
    # مشخصات هویتی تکمیلی
    previous_first_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name="نام قبلی",
    )
    previous_last_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name="نام خانوادگی قبلی",
    )
    father_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name="نام پدر",
    )
    english_first_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name="نام انگلیسی",
    )
    english_last_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name="نام خانوادگی انگلیسی",
    )
    birth_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ تولد",
    )
    birth_place_province = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="استان محل تولد",
    )
    birth_place_city = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="شهر محل تولد",
    )
    id_issue_province = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="استان محل صدور شناسنامه",
    )
    id_issue_city = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="شهر محل صدور شناسنامه",
    )
    marital_status = models.CharField(
        max_length=16,
        choices=MaritalStatus.choices,
        blank=True,
        default="",
        verbose_name="وضعیت تأهل",
    )

    # اطلاعات هویتی
    national_code = models.CharField(
        max_length=10,
        unique=True,
        null=True,
        blank=True,
        validators=[validate_national_code],
        verbose_name="کد ملی",
    )

    # اطلاعات عضویت
    # شناسه رسمی مشترک پرونده کارآموزی و پروانه وکالت.
    # شماره پرونده/پروانه باید یکتا باشد؛ شماره کارآموزی و پروانه وکالت یک شناسه هستند.
    license_number = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        verbose_name="شماره پرونده/پروانه",
        help_text="شناسه رسمی عضو در کانون؛ شماره کارآموزی و پروانه وکالت یک شناسه هستند.",
    )

    member_type = models.CharField(
        max_length=20,
        choices=MemberType.choices,
        verbose_name="نوع عضو",
    )

    membership_status = models.CharField(
        max_length=20,
        choices=MembershipStatus.choices,
        default=MembershipStatus.ACTIVE,
        verbose_name="وضعیت عضویت",
    )

    membership_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ عضویت",
    )

    notes = models.TextField(
        blank=True,
        verbose_name="توضیحات",
    )

    # اطلاعات تکمیلی پروفایل حرفه‌ای وکیل
    office_phone = models.CharField(
        max_length=25,
        blank=True,
        verbose_name="تلفن دفتر",
    )
    office_address = models.TextField(
        blank=True,
        verbose_name="نشانی دفتر",
    )
    # اطلاعات محل سکونت و ارتباطی
    home_phone = models.CharField(
        max_length=25,
        blank=True,
        verbose_name="تلفن منزل",
    )
    home_address = models.TextField(
        blank=True,
        verbose_name="نشانی منزل",
    )
    home_postal_code = models.CharField(
        max_length=10,
        blank=True,
        verbose_name="کد پستی منزل",
    )
    origin_bar_name = models.CharField(
        max_length=180,
        blank=True,
        verbose_name="کانون مبدأ عضویت",
    )
    support_fund_code = models.CharField(
        max_length=64,
        blank=True,
        verbose_name="شماره صندوق حمایت",
    )
    postal_code = models.CharField(
        max_length=10,
        blank=True,
        verbose_name="کد پستی دفتر",
    )
    education_level = models.CharField(
        max_length=20,
        blank=True,
        choices=[
            ("associate", "کاردانی"),
            ("bachelor", "کارشناسی"),
            ("master", "کارشناسی ارشد"),
            ("doctorate", "دکتری"),
            ("other", "سایر"),
        ],
        verbose_name="مقطع تحصیلی",
    )
    education_field = models.CharField(
        max_length=120,
        blank=True,
        verbose_name="رشته تحصیلی",
    )
    university_name = models.CharField(
        max_length=160,
        blank=True,
        verbose_name="دانشگاه",
    )
    graduation_year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="سال فراغت از تحصیل",
    )
    practice_areas = models.TextField(
        blank=True,
        verbose_name="حوزه‌های فعالیت",
    )
    profile_photo = models.FileField(
        upload_to=member_profile_photo_upload_to,
        storage=PrivateMemberProfileStorage(),
        blank=True,
        verbose_name="تصویر پروفایل",
    )

    # اطلاعات سیستمی
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="تاریخ ایجاد",
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="آخرین ویرایش",
    )

    def clean(self):
        super().clean()

        errors = {}

        self.national_code = normalize_national_code(
            self.national_code
        )

        if self.national_code:
            try:
                validate_national_code(self.national_code)
            except ValidationError as exc:
                errors["national_code"] = exc.messages

        self.license_number = normalize_case_number(self.license_number)

        if (
            self.membership_date
            and self.membership_date > timezone.localdate()
        ):
            errors["membership_date"] = (
                "تاریخ عضویت نمی‌تواند در آینده باشد."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.national_code = normalize_national_code(
            self.national_code
        )
        self.license_number = normalize_case_number(self.license_number)

        if self.national_code:
            validate_national_code(self.national_code)

        super().save(*args, **kwargs)

    @property
    def license_number_last_four(self):
        """Last four characters of the official license/file number."""
        value = (self.license_number or "").strip()
        return value[-4:] if value else ""

    def __str__(self):
        full_name = f"{self.first_name or ''} {self.last_name or ''}".strip()
        display_name = (
            full_name
            or self.user.mobile
            or self.user.username
        )

        if self.license_number:
            return f"{display_name} - شماره پرونده/پروانه {self.license_number}"

        return display_name

    class Meta:
        verbose_name = "پرونده عضو"
        verbose_name_plural = "پرونده اعضا"
        ordering = ("-created_at",)

class MemberEducation(models.Model):

    class DegreeLevel(models.TextChoices):
        DIPLOMA = "diploma", "دیپلم"
        ASSOCIATE = "associate", "کاردانی"
        BACHELOR = "bachelor", "کارشناسی"
        MASTER = "master", "کارشناسی ارشد"
        DOCTORATE = "doctorate", "دکتری"
        OTHER = "other", "سایر"

    member_profile = models.ForeignKey(
        MemberProfile,
        on_delete=models.CASCADE,
        related_name="educations",
        verbose_name="عضو",
    )
    degree_group = models.CharField(
        max_length=120,
        blank=True,
        verbose_name="گروه تحصیلی",
    )
    degree_level = models.CharField(
        max_length = 20,
        choices = DegreeLevel.choices,
        blank = True,
        default = "",
        verbose_name = "مقطع تحصیلی",
    )
    field_of_study = models.CharField(
        max_length=180,
        blank=True,
        verbose_name="رشته تحصیلی",
    )
    university_name = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="دانشگاه یا مؤسسه آموزشی",
    )
    graduation_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ فارغ‌التحصیلی",
    )
    graduation_year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="سال فارغ‌التحصیلی",
    )
    notes = models.TextField(
        blank=True,
        verbose_name="توضیحات",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="تاریخ ثبت",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="آخرین ویرایش",
    )

    class Meta:
        verbose_name = "سابقه تحصیلی"
        verbose_name_plural = "سوابق تحصیلی اعضا"
        ordering = ("-graduation_date", "-pk")

    def __str__(self):
        return f"{self.get_degree_level_display()} - {self.university_name}"

class MemberTransfer(models.Model):

    member_profile = models.ForeignKey(
        MemberProfile,
        on_delete=models.CASCADE,
        related_name="transfers",
        verbose_name="عضو",
    )
    source_bar = models.CharField(
        max_length=180,
        blank=True,
        verbose_name="کانون مبدأ",
    )
    source_province = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="استان مبدأ",
    )
    source_city = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="شهر مبدأ",
    )
    destination_bar = models.CharField(
        max_length=180,
        blank=True,
        verbose_name="کانون مقصد",
    )
    destination_province = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="استان مقصد",
    )
    destination_city = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="شهر مقصد",
    )
    transfer_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ انتقال",
    )
    decision_number = models.CharField(
        max_length=64,
        blank=True,
        verbose_name="شماره مصوبه انتقال",
    )
    decision_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="تاریخ مصوبه",
    )
    notes = models.TextField(
        blank=True,
        verbose_name="توضیحات",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="تاریخ ثبت",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="آخرین ویرایش",
    )

    class Meta:
        verbose_name = "سابقه انتقال"
        verbose_name_plural = "سوابق انتقال اعضا"
        ordering = ("-transfer_date", "-pk")

    def __str__(self):
        return (
            f"{self.source_bar or 'مبدأ نامشخص'} "
            f"← {self.destination_bar or 'مقصد نامشخص'}"
        )

class ProfilePhotoEditWindow(models.Model):
    """A time window during which lawyers may update their profile photo."""

    title = models.CharField(
        max_length=120,
        verbose_name="عنوان بازه",
        help_text="مثلاً: نوبت به‌روزرسانی تصویر پروفایل آذرماه",
    )
    starts_at = models.DateTimeField(verbose_name="شروع بازه")
    ends_at = models.DateTimeField(verbose_name="پایان بازه")
    is_active = models.BooleanField(default=True, verbose_name="فعال")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="profile_photo_edit_windows",
        verbose_name="ایجادکننده",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="آخرین ویرایش")

    class Meta:
        verbose_name = "بازه مجاز ویرایش عکس وکیل"
        verbose_name_plural = "بازه‌های مجاز ویرایش عکس وکلا"
        ordering = ("-starts_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")),
                name="mem_photo_window_range_ck",
            ),
        ]

    @classmethod
    def active_now(cls, *, at=None):
        at = at or timezone.now()
        return cls.objects.filter(
            is_active=True,
            starts_at__lte=at,
            ends_at__gt=at,
        ).order_by("ends_at", "starts_at").first()

    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "پایان بازه باید بعد از زمان شروع باشد."})

    def __str__(self) :
        return self.title

from .notification_models import MemberNotification
from . import notification_signals
