
from django.contrib import admin

from .models import (
    MemberProfile,
    MemberEducation,
    MemberTransfer,
)


class MemberEducationInline(admin.TabularInline):
    model = MemberEducation
    extra = 0
    show_change_link = True
    fields = (
        "degree_group",
        "degree_level",
        "field_of_study",
        "university_name",
        "graduation_date",
        "graduation_year",
        "notes",
    )


class MemberTransferInline(admin.TabularInline):
    model = MemberTransfer
    extra = 0
    show_change_link = True
    fields = (
        "source_bar",
        "source_province",
        "source_city",
        "destination_bar",
        "destination_province",
        "destination_city",
        "transfer_date",
        "decision_number",
        "decision_date",
        "notes",
    )


@admin.register(MemberProfile)
class MemberProfileAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "get_full_name",
        "license_number",
        "member_type",
        "membership_status",
        "membership_date",
        "created_at",
    )

    list_filter = (
        "member_type",
        "membership_status",
        "marital_status",
        "membership_date",
    )

    search_fields = (
        "first_name",
        "last_name",
        "previous_first_name",
        "previous_last_name",
        "father_name",
        "national_code",
        "license_number",
        "user__username",
        "user__mobile",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
        "get_mobile",
        "education_level",
        "education_field",
        "university_name",
        "graduation_year",
    )

    autocomplete_fields = ("user",)
    list_select_related = ("user",)
    ordering = ("-created_at",)
    date_hierarchy = "created_at"

    inlines = (
        MemberEducationInline,
        MemberTransferInline,
    )

    fieldsets = (
        (
            "حساب کاربری",
            {
                "fields": (
                    "user",
                    "get_mobile",
                ),
            },
        ),
        (
            "مشخصات هویتی",
            {
                "fields": (
                    "first_name",
                    "last_name",
                    "previous_first_name",
                    "previous_last_name",
                    "father_name",
                    "english_first_name",
                    "english_last_name",
                    "national_code",
                    "birth_date",
                    "marital_status",
                ),
            },
        ),
        (
            "محل تولد و صدور شناسنامه",
            {
                "fields": (
                    "birth_place_province",
                    "birth_place_city",
                    "id_issue_province",
                    "id_issue_city",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "اطلاعات عضویت و پروانه",
            {
                "fields": (
                    "license_number",
                    "member_type",
                    "membership_status",
                    "membership_date",
                    "origin_bar_name",
                    "support_fund_code",
                ),
            },
        ),
        (
            "اطلاعات دفتر وکالت",
            {
                "fields": (
                    "office_phone",
                    "office_address",
                    "postal_code",
                    "practice_areas",
                ),
            },
        ),
        (
            "اطلاعات محل سکونت",
            {
                "fields": (
                    "home_phone",
                    "home_address",
                    "home_postal_code",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "تصویر و توضیحات",
            {
                "fields": (
                    "profile_photo",
                    "notes",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "اطلاعات تحصیلی قدیمی (فقط مشاهده)",
            {
                "fields": (
                    "education_level",
                    "education_field",
                    "university_name",
                    "graduation_year",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "اطلاعات سیستمی",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                ),
                "classes": ("collapse",),
            },
        ),
    )

    @admin.display(description="نام و نام خانوادگی")
    def get_full_name(self, obj):
        full_name = (
            f"{obj.first_name or ''} {obj.last_name or ''}".strip()
        )
        return full_name or obj.user.mobile or obj.user.username

    @admin.display(description="شماره موبایل")
    def get_mobile(self, obj):
        return obj.user.mobile or "-"


@admin.register(MemberEducation)
class MemberEducationAdmin(admin.ModelAdmin):

    list_display = (
        "member_profile",
        "degree_level",
        "field_of_study",
        "university_name",
        "graduation_year",
    )

    list_filter = (
        "degree_level",
        "graduation_year",
    )

    search_fields = (
        "member_profile__first_name",
        "member_profile__last_name",
        "member_profile__license_number",
        "member_profile__national_code",
        "field_of_study",
        "university_name",
    )

    autocomplete_fields = ("member_profile",)
    list_select_related = ("member_profile",)


@admin.register(MemberTransfer)
class MemberTransferAdmin(admin.ModelAdmin):

    list_display = (
        "member_profile",
        "source_bar",
        "destination_bar",
        "transfer_date",
        "decision_number",
    )

    list_filter = (
        "source_province",
        "destination_province",
        "transfer_date",
    )

    search_fields = (
        "member_profile__first_name",
        "member_profile__last_name",
        "member_profile__license_number",
        "member_profile__national_code",
        "source_bar",
        "destination_bar",
        "decision_number",
    )

    autocomplete_fields = ("member_profile",)
    list_select_related = ("member_profile",)
