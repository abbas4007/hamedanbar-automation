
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
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.urls import reverse

from .appointment_models import (
    OrganizationalAppointment,
    OrganizationalPosition,
)

from .appointment_admin_forms import (
    OrganizationalAppointmentAdminForm,
    OrganizationalPositionAdminForm,
)

from .appointment_services import (
    assign_appointment,
    end_appointment,
)
from .employee_admin import EmployeeManagementAdminMixin
from .organizational_unit_admin_forms import OrganizationalUnitAdminForm

class OrganizationalUnitInline(admin.TabularInline):
    model = OrganizationalUnit
    form = OrganizationalUnitAdminForm
    extra = 0
    fields = (
        "name",
        "code",
        "unit_type",
        "parent",
        "is_routable",
        "is_active",
    )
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
    form = OrganizationalUnitAdminForm
    list_display = (
        "name",
        "code",
        "association",
        "unit_type",
        "parent",
        "is_routable",
        "is_active",
    )
    list_filter = ("association", "unit_type", "is_routable", "is_active")
    search_fields = ("name", "code", "association__name")
    list_select_related = ("association", "parent")


@admin.register(StaffMembership)
class StaffMembershipAdmin(EmployeeManagementAdminMixin, admin.ModelAdmin):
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
# =========================================================
# Organizational Position Admin
# =========================================================

@admin.register(OrganizationalPosition)
class OrganizationalPositionAdmin(admin.ModelAdmin):

    form = OrganizationalPositionAdminForm

    list_display = (
        "title",
        "association",
        "scope",
        "unit_type",
        "max_active_holders",
        "allow_members",
        "allow_staff",
        "is_active",
    )

    list_filter = (
        "association",
        "scope",
        "unit_type",
        "is_active",
        "allow_members",
        "allow_staff",
    )

    search_fields = (
        "title",
        "association__name",
    )

    list_select_related = ("association",)

    readonly_fields = (
        "created_at",
        "updated_at",
    )

    ordering = ("association", "title")

    def has_module_permission(self, request):
        user = request.user

        return (
            user.is_superuser
            or user.has_perm(
                "organizations.manage_organizational_positions"
            )
            or user.has_perm(
                "organizations.view_organizationalposition"
            )
        )

    def has_view_permission(self, request, obj=None):
        return (
            request.user.has_perm(
                "organizations.manage_organizational_positions"
            )
            or request.user.has_perm(
                "organizations.view_organizationalposition"
            )
        )

    def has_add_permission(self, request):
        return request.user.has_perm(
            "organizations.manage_organizational_positions"
        )

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm(
            "organizations.manage_organizational_positions"
        )

    def has_delete_permission(self, request, obj=None):
        # Position definitions are deactivated, not deleted.
        return False

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))

        if obj is not None:
            # HMB_POSITION_INTERNAL_CODE_V2: technical code is internal and must not be rendered.
            fields.extend((
                "association",
                "scope",
                "unit_type",
            ))

        return tuple(fields)


# =========================================================
# Organizational Appointment Admin
# =========================================================

@admin.register(OrganizationalAppointment)
class OrganizationalAppointmentAdmin(admin.ModelAdmin):

    form = OrganizationalAppointmentAdminForm

    list_display = (
        "person_name",
        "position_title_snapshot",
        "association",
        "unit",
        "started_at",
        "ended_at",
        "appointment_status",
    )

    list_filter = (
        "association",
        "position",
        "unit",
        "started_at",
        "ended_at",
    )

    search_fields = (
        "member_association_membership__member_profile__user__username",
        "member_association_membership__member_profile__first_name",
        "member_association_membership__member_profile__last_name",
        "staff_membership__user__username",
        "staff_membership__user__first_name",
        "staff_membership__user__last_name",
        "position_title_snapshot",
    )

    list_select_related = (
        "association",
        "unit",
        "position",
        "member_association_membership__member_profile__user",
        "staff_membership__user",
    )

    ordering = ("-started_at", "-pk")

    actions = ("end_selected_appointments",)

    def has_module_permission(self, request):
        user = request.user

        permissions = (
            "organizations.view_organizational_appointments",
            "organizations.view_organizational_appointment_history",
            "organizations.assign_organizational_appointments",
            "organizations.end_organizational_appointments",
        )

        return user.is_superuser or any(
            user.has_perm(permission)
            for permission in permissions
        )

    def has_view_permission(self, request, obj=None):
        user = request.user

        return any(
            user.has_perm(permission)
            for permission in (
                "organizations.view_organizational_appointments",
                "organizations.view_organizational_appointment_history",
                "organizations.assign_organizational_appointments",
                "organizations.end_organizational_appointments",
            )
        )

    def has_add_permission(self, request):
        return request.user.has_perm(
            "organizations.assign_organizational_appointments"
        )

    def has_change_permission(self, request, obj=None):
        # Change permission is only used to expose the controlled
        # appointment-ending action. Fields remain read-only.
        return request.user.has_perm(
            "organizations.end_organizational_appointments"
        )

    def has_delete_permission(self, request, obj=None):
        # Appointment records are historical and cannot be deleted.
        return False

    def get_queryset(self, request):
        queryset = super().get_queryset(request)

        queryset = queryset.select_related(
            "association",
            "unit",
            "position",
            "member_association_membership__member_profile__user",
            "staff_membership__user",
        )

        if not request.user.has_perm(
            "organizations.view_organizational_appointment_history"
        ):
            queryset = queryset.filter(ended_at__isnull=True)

        return queryset

    def get_fields(self, request, obj=None):
        if obj is None:
            return (
                "association",
                "person_type",
                "position",
                "unit",
                "member_association_membership",
                "staff_membership",
                "started_at",
                "notes",
            )

        return tuple(
            field.name
            for field in self.model._meta.fields
        )

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()

        return tuple(
            field.name
            for field in self.model._meta.fields
        )

    @admin.display(description="شخص منصوب")
    def person_name(self, obj):
        user = obj.user

        if user is None:
            return "—"

        return user.get_full_name() or user.get_username()

    @admin.display(description="وضعیت")
    def appointment_status(self, obj):
        if obj.ended_at is not None:
            return "پایان‌یافته"

        if obj.started_at > timezone.localdate():
            return "آینده"

        return "فعال"

    def save_model(self, request, obj, form, change):
        if change:
            raise PermissionDenied(
                "ویرایش مستقیم سوابق انتصاب مجاز نیست."
            )

        appointment = assign_appointment(
            actor=request.user,
            association_id=obj.association_id,
            position_id=obj.position_id,
            unit_id=obj.unit_id,
            member_association_membership_id=(
                obj.member_association_membership_id
            ),
            staff_membership_id=obj.staff_membership_id,
            started_at=obj.started_at,
            notes=obj.notes,
        )

        # Copy the service-created instance into the admin form instance.
        obj.__dict__.update(appointment.__dict__)

    def change_view(
        self,
        request,
        object_id,
        form_url="",
        extra_context=None,
    ):
        extra_context = extra_context or {}

        extra_context.update({
            "show_save": False,
            "show_save_and_continue": False,
            "show_save_and_add_another": False,
        })

        return super().change_view(
            request,
            object_id,
            form_url,
            extra_context=extra_context,
        )

    def changeform_view(
        self,
        request,
        object_id=None,
        form_url="",
        extra_context=None,
    ):
        try:
            return super().changeform_view(
                request,
                object_id,
                form_url,
                extra_context,
            )

        except ValidationError as exc:
            self.message_user(
                request,
                " ".join(exc.messages),
                level=messages.ERROR,
            )

        except IntegrityError:
            self.message_user(
                request,
                "ثبت انتصاب به دلیل محدودیت داده‌ای انجام نشد.",
                level=messages.ERROR,
            )

        changelist_url = reverse(
            "admin:organizations_organizationalappointment_changelist"
        )

        return HttpResponseRedirect(changelist_url)

    @admin.action(
        description="خاتمه مسئولیت افراد انتخاب‌شده",
        permissions=["change"],
    )
    def end_selected_appointments(self, request, queryset):
        if not request.user.has_perm(
            "organizations.end_organizational_appointments"
        ):
            self.message_user(
                request,
                "مجوز خاتمه انتصاب را ندارید.",
                level=messages.ERROR,
            )
            return

        successful = 0
        failed = 0

        for appointment in queryset.order_by("pk"):
            try:
                end_appointment(
                    actor=request.user,
                    appointment_id=appointment.pk,
                    ended_at=timezone.localdate(),
                )

            except ValidationError as exc:
                failed += 1
                self.message_user(
                    request,
                    f"انتصاب #{appointment.pk}: {' '.join(exc.messages)}",
                    level=messages.ERROR,
                )

            except IntegrityError:
                failed += 1
                self.message_user(
                    request,
                    f"خاتمه انتصاب #{appointment.pk} انجام نشد.",
                    level=messages.ERROR,
                )

            else:
                successful += 1

        if successful:
            self.message_user(
                request,
                f"{successful} انتصاب با موفقیت خاتمه یافت.",
                level=messages.SUCCESS,
            )

        if failed:
            self.message_user(
                request,
                f"خاتمه {failed} انتصاب ناموفق بود.",
                level=messages.WARNING,
            )