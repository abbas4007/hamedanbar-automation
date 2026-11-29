
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User,OTPCode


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
admin.site.register(OTPCode)