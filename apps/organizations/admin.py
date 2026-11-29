
from django.contrib import admin, messages
from .leadership_models import AssociationLeadershipAssignment
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.utils import timezone

from .models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from .services import appoint_unit_manager


class OrganizationalUnitInline(admin.TabularInline):
    model = OrganizationalUnit
    extra = 0
    fields = ("name", "code", "parent", "is_active")
    show_change_link = True


class UnitAssignmentInline(admin.TabularInline):
    model = UnitAssignment
    extra = 0
    fields = (
        "unit",
        "title",
        "role",
        "is_primary",
        "is_active",
        "started_at",
        "ended_at",
    )
    readonly_fields = ("role",)
    can_delete = False
    show_change_link = True


@admin.register(Association)
class AssociationAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    readonly_fields = ("created_at", "updated_at")
    inlines = (OrganizationalUnitInline,)


@admin.register(OrganizationalUnit)
class OrganizationalUnitAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "association",
        "parent",
        "is_active",
    )
    list_filter = ("association", "is_active")
    search_fields = ("name", "code", "association__name")
    list_select_related = ("association", "parent")


@admin.register(StaffMembership)
class StaffMembershipAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "association",
        "employee_number",
        "status",
        "joined_at",
        "ended_at",
    )
    list_filter = ("association", "status")
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__mobile",
        "employee_number",
    )
    list_select_related = ("user", "association")
    readonly_fields = ("created_at",)
    inlines = (UnitAssignmentInline,)


@admin.register(UnitAssignment)
class UnitAssignmentAdmin(admin.ModelAdmin):
    list_display = (
        "membership",
        "unit",
        "title",
        "role",
        "is_primary",
        "is_active",
        "started_at",
        "ended_at",
    )

    list_filter = (
        "role",
        "is_active",
        "is_primary",
        "unit__association",
        "unit",
    )

    search_fields = (
        "membership__user__username",
        "membership__user__first_name",
        "membership__user__last_name",
        "unit__name",
        "title",
    )

    list_select_related = (
        "membership__user",
        "membership__association",
        "unit",
    )

    readonly_fields = ("role",)

    actions = ("appoint_selected_as_unit_manager",)

    @admin.action(
        description="تعیین کارمند منتخب به‌عنوان مسئول واحد"
    )
    def appoint_selected_as_unit_manager(self, request, queryset):
        assignments = list(
            queryset.select_related(
                "membership",
                "membership__user",
                "unit",
            ).order_by("unit_id", "pk")
        )

        if not assignments:
            self.message_user(
                request,
                "هیچ انتسابی انتخاب نشده است.",
                level=messages.WARNING,
            )
            return

        # Only one candidate can be selected for each unit per action.
        selected_unit_ids = [item.unit_id for item in assignments]

        if len(selected_unit_ids) != len(set(selected_unit_ids)):
            self.message_user(
                request,
                "برای هر واحد فقط یک کارمند را در هر بار عملیات انتخاب کنید.",
                level=messages.ERROR,
            )
            return

        successful = 0
        failed = 0

        for assignment in assignments:
            if not assignment.is_active:
                self.message_user(
                    request,
                    f"انتساب {assignment} غیرفعال است و قابل انتخاب نیست.",
                    level=messages.ERROR,
                )
                failed += 1
                continue

            try:
                appoint_unit_manager(
                    membership_id=assignment.membership_id,
                    unit_id=assignment.unit_id,
                    title=assignment.title or "مسئول واحد",
                    effective_date=timezone.localdate(),
                )
            except ValidationError as exc:
                self.message_user(
                    request,
                    " ".join(exc.messages),
                    level=messages.ERROR,
                )
                failed += 1
            except IntegrityError:
                self.message_user(
                    request,
                    f"تغییر مسئول واحد «{assignment.unit.name}» "
                    "به دلیل محدودیت داده‌ای انجام نشد.",
                    level=messages.ERROR,
                )
                failed += 1
            else:
                successful += 1

        if successful:
            self.message_user(
                request,
                f"مسئولیت {successful} واحد با موفقیت به‌روزرسانی شد.",
                level=messages.SUCCESS,
            )

    def has_delete_permission(self, request, obj=None):
        # Assignment records are historical organizational records.
        return False

@admin.register(AssociationLeadershipAssignment)
class AssociationLeadershipAssignmentAdmin(admin.ModelAdmin):
    """Admin UI for association-wide president/internal-manager appointments."""

    list_display = ("association", "membership", "role", "started_at", "ended_at")
    list_filter = ("association", "role")
    search_fields = (
        "association__name",
        "membership__user__username",
        "membership__user__first_name",
        "membership__user__last_name",
    )
    list_select_related = ("association", "membership", "membership__user")

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ("created_at",)
        if obj.ended_at is not None:
            return tuple(field.name for field in self.model._meta.fields)
        # A live appointment is immutable except for its one-way closure date.
        return ("association", "membership", "role", "started_at", "created_at")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        # Appointment history is preserved; close it by setting ended_at.
        return False
