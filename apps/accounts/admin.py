
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User, OTPCode


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = (
        "id",
        "username",
        "first_name",
        "last_name",
        "mobile",
        "is_active",
        "is_staff",
    )

    search_fields = (
        "username",
        "first_name",
        "last_name",
        "mobile",
    )

    fieldsets = UserAdmin.fieldsets + (
        (
            "اطلاعات تکمیلی",
            {
                "fields": ("mobile",),
            },
        ),
    )

    add_fieldsets = UserAdmin.add_fieldsets + (
        (
            "اطلاعات تکمیلی",
            {
                "classes": ("wide",),
                "fields": ("mobile",),
            },
        ),
    )

    @staticmethod
    def _superuser_only(request):
        user = getattr(request, "user", None)
        return bool(
            user
            and getattr(user, "is_authenticated", False)
            and getattr(user, "is_active", False)
            and getattr(user, "is_superuser", False)
        )

    def has_module_permission(self, request):
        return self._superuser_only(request)

    def has_view_permission(self, request, obj=None):
        return self._superuser_only(request)

    def has_add_permission(self, request):
        return self._superuser_only(request)

    def has_change_permission(self, request, obj=None):
        return self._superuser_only(request)

    def has_delete_permission(self, request, obj=None):
        return self._superuser_only(request)


@admin.register(OTPCode)
class OTPCodeAdmin(admin.ModelAdmin):
    """OTP hashes and lifecycle metadata are visible to superusers only."""

    list_display = ("id", "user", "mobile", "status", "created_at", "expires_at", "attempts")
    list_filter = ("status", "created_at")
    search_fields = ("user__username", "mobile")
    list_select_related = ("user",)
    readonly_fields = tuple(
        field.name for field in OTPCode._meta.fields
    )

    @staticmethod
    def _superuser_only(request):
        user = getattr(request, "user", None)
        return bool(
            user
            and getattr(user, "is_authenticated", False)
            and getattr(user, "is_active", False)
            and getattr(user, "is_superuser", False)
        )

    def has_module_permission(self, request):
        return self._superuser_only(request)

    def has_view_permission(self, request, obj=None):
        return self._superuser_only(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

# HMB_INTERNAL_SMS_BACKEND_V1
from django.conf import settings as _hmb_sms_settings
from django.utils import timezone as _hmb_sms_timezone
from django.utils.html import format_html as _hmb_sms_format_html
from .development_sms_models import DevelopmentSMSMessage as _HMBDevelopmentSMSMessage


@admin.register(_HMBDevelopmentSMSMessage)
class DevelopmentSMSMessageAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "destination_mobile", "recipient", "transport", "is_sensitive")
    list_filter = ("kind", "is_sensitive", "created_at")
    search_fields = ("destination_mobile", "recipient__username", "recipient__first_name", "recipient__last_name", "message")
    ordering = ("-created_at", "-pk")
    fields = ("created_at", "kind", "recipient", "destination_mobile", "message_preview", "transport", "is_sensitive", "expires_at")
    readonly_fields = fields

    def has_module_permission(self, request):
        return bool(_hmb_sms_settings.DEBUG and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return bool(_hmb_sms_settings.DEBUG and request.user.is_superuser)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not (_hmb_sms_settings.DEBUG and request.user.is_superuser):
            return queryset.none()
        return queryset.select_related("recipient")

    @admin.display(description="متن پیامک")
    def message_preview(self, obj):
        if obj.is_sensitive and obj.expires_at and obj.expires_at <= _hmb_sms_timezone.now():
            return "محتوای کد به دلیل انقضا پنهان شده است."
        return _hmb_sms_format_html("<pre style='white-space:pre-wrap;direction:rtl;text-align:right'>{}</pre>", obj.message)

