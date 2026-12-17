from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.accounts.models import OTPCode
from apps.accounts.development_sms_models import DevelopmentSMSMessage
from apps.organizations.appointment_models import MemberAssociationMembership, OrganizationalAppointment, OrganizationalPosition
from apps.organizations.appointment_services import assign_appointment, end_appointment
from apps.organizations.employee_admin import EmployeeManagementAdminMixin
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.leadership_services import (
    assign_association_leadership_role,
    end_association_leadership_role,
)
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.organizations.services import (
    assign_staff_to_unit,
    create_organizational_unit,
    deactivate_organizational_unit,
    deactivate_staff_membership,
    end_unit_assignment,
    transfer_primary_assignment,
)
from apps.secretariat.online_request_models import OnlineRequestReceptionSetting

from .staff_organization_forms import (
    ActionDateForm,
    AssociationLeadershipManagementForm,
    AssociationManagementForm,
    EmployeeOnboardingForm,
    OnlineRequestReceptionSettingForm,
    OrganizationalAppointmentManagementForm,
    OrganizationalPositionManagementForm,
    OrganizationalUnitManagementForm,
    PrimaryAssignmentTransferForm,
    StaffMembershipManagementForm,
    UnitAssignmentManagementForm,
    UnitAssignmentTitleForm,
)


# Permission checks deliberately mirror the permissions already used by the
# corresponding Django Admin models. The built-in admin remains available as
# a technical fallback, but no daily action below requires it.
def _has(user, permission: str) -> bool:
    return bool(user.is_active and (user.is_superuser or user.has_perm(permission)))


def _require(user, permission: str, message: str | None = None) -> None:
    if not _has(user, permission):
        raise PermissionDenied(message or "برای انجام این عملیات مجوز کافی ندارید.")


def _require_any(user, *permissions: str) -> None:
    if not user.is_active or not (user.is_superuser or any(user.has_perm(p) for p in permissions)):
        raise PermissionDenied("برای مشاهده این بخش مجوز کافی ندارید.")


def _staff_management_context(**kwargs):
    return kwargs


def _render_list(request, *, title, subtitle, headers, rows, actions=None, empty_message="موردی برای نمایش وجود ندارد."):
    return render(
        request,
        "accounts/staff_organization_list.html",
        {
            "page_title": title,
            "page_subtitle": subtitle,
            "table_headers": headers,
            "table_rows": rows,
            "actions": actions or [],
            "empty_message": empty_message,
        },
    )


def _render_form(request, *, form, title, submit_label="ذخیره", back_url=None, help_text=None):
    return render(
        request,
        "accounts/staff_organization_form.html",
        {
            "form": form,
            "page_title": title,
            "submit_label": submit_label,
            "back_url": back_url or reverse("accounts:staff_management_home"),
            "help_text": help_text,
        },
    )


def _form_error_message(form) -> str:
    errors = []
    for field_errors in form.errors.values():
        errors.extend(str(error) for error in field_errors)
    return "؛ ".join(errors) or "اطلاعات واردشده معتبر نیست."


def _staff_memberships_queryset():
    return StaffMembership.objects.select_related(
        "association", "user"
    ).prefetch_related("assignments__unit").order_by(
        "association__name", "user__last_name", "user__first_name", "pk"
    )


@login_required
def staff_management_home(request):
    _require_any(
        request.user,
        "accounts.view_user",
        "members.view_memberprofile",
        "organizations.view_association",
        "organizations.add_association",
        "organizations.change_association",
        "organizations.view_organizationalunit",
        "organizations.add_organizationalunit",
        "organizations.change_organizationalunit",
        "organizations.view_staffmembership",
        "organizations.change_staffmembership",
        "organizations.view_unitassignment",
        "organizations.view_organizationalposition",
        "organizations.view_organizational_appointments",
        "organizations.view_organizational_appointment_history",
        "organizations.assign_organizational_appointments",
        "organizations.end_organizational_appointments",
        "organizations.manage_organizational_positions",
        "organizations.add_staffmembership",
        "organizations.add_unitassignment",
        "secretariat.view_onlinerequestreceptionsetting",
        "secretariat.add_onlinerequestreceptionsetting",
        "secretariat.change_onlinerequestreceptionsetting",
        "auditlog.view_auditlog_sensitive",
        "secretariat.view_letter",
    )

    user = request.user
    tiles = []

    def add(label, description, url_name, permission, *, url_kwargs=None):
        if _has(user, permission):
            tiles.append({"label": label, "description": description, "url": reverse(url_name, kwargs=url_kwargs or {})})

    add("حساب‌های کارکنان", "ایجاد و مدیریت حساب‌های پرسنل و نقش‌های دسترسی", "accounts:staff_users", "accounts.view_user")
    if user.is_superuser or user.groups.filter(name=MANAGERS_GROUP_NAME).exists():
        tiles.append({"label": "پرونده اعضا", "description": "مشاهده و ویرایش پرونده وکلا و کارآموزان", "url": reverse("accounts:staff_member_profiles")})
    if user.is_superuser or user.groups.filter(name=MANAGERS_GROUP_NAME).exists():
        tiles.append({"label": "مدیریت وکلا و کارآموزان", "description": "فهرست اعضا و عملیات ورود اطلاعات", "url": reverse("accounts:staff_lawyers")})
        tiles.append({"label": "مدیریت تصاویر اعضا", "description": "مدیریت گروهی تصاویر وکلا و کارآموزان", "url": reverse("accounts:staff_lawyer_photos")})
    if _has(user, "organizations.view_association") or _has(user, "organizations.change_association"):
        tiles.append({"label": "ساختار کانون", "description": "مشخصات کانون و واحدهای سازمانی و زیرمجموعه‌ها", "url": reverse("accounts:staff_associations")})
    elif _has(user, "organizations.add_association"):
        tiles.append({"label": "ثبت کانون", "description": "افزودن کانون جدید", "url": reverse("accounts:staff_association_create")})

    if _has(user, "organizations.view_organizationalunit") or _has(user, "organizations.change_organizationalunit"):
        tiles.append({"label": "واحدهای سازمانی", "description": "تعریف، اصلاح و غیرفعال‌سازی واحدها", "url": reverse("accounts:staff_org_units")})
    elif _has(user, "organizations.add_organizationalunit"):
        tiles.append({"label": "ثبت واحد سازمانی", "description": "افزودن واحد یا زیرواحد جدید", "url": reverse("accounts:staff_org_unit_create")})

    if _has(user, "organizations.view_staffmembership") or _has(user, "organizations.change_staffmembership"):
        tiles.append({"label": "کارکنان کانون", "description": "پرونده همکاری، عنوان شغلی، انتساب واحد و سوابق پرسنل", "url": reverse("accounts:staff_memberships")})
    elif _has(user, "organizations.add_staffmembership") and _has(user, "organizations.add_unitassignment"):
        tiles.append({"label": "ثبت کارمند", "description": "ایجاد پرونده همکاری و تعیین واحد اصلی", "url": reverse("accounts:staff_membership_create")})

    if _has(user, "organizations.view_organizationalposition") or _has(user, "organizations.manage_organizational_positions"):
        tiles.append({"label": "سمت‌های سازمانی", "description": "تعریف سمت‌ها و ظرفیت مجاز هر سمت", "url": reverse("accounts:staff_org_positions")})

    appointment_permissions = (
        "organizations.view_organizational_appointments",
        "organizations.view_organizational_appointment_history",
        "organizations.assign_organizational_appointments",
        "organizations.end_organizational_appointments",
    )
    if any(_has(user, permission) for permission in appointment_permissions):
        tiles.append({"label": "انتصاب‌های سازمانی", "description": "انتصاب و خاتمه مسئولیت و مشاهده سوابق", "url": reverse("accounts:staff_org_appointments")})
    if user.is_superuser:
        tiles.append({"label": "مدیر داخلی کانون", "description": "ثبت و خاتمه مسئولیت مدیر داخلی کارمند و نگهداری تاریخچه", "url": reverse("accounts:staff_org_leadership")})
    if any(_has(user, perm) for perm in ("secretariat.view_onlinerequestreceptionsetting", "secretariat.add_onlinerequestreceptionsetting", "secretariat.change_onlinerequestreceptionsetting")):
        tiles.append({"label": "مسئول پذیرش درخواست آنلاین", "description": "تعیین کارمند واجد شرایط دبیرخانه", "url": reverse("accounts:staff_reception_settings")})
    if user.is_superuser:
        tiles.append({"label": "قالب درخواست‌های آنلاین", "description": "مدیریت متن‌ها و فرم‌های پویا از صفحه اختصاصی دبیرخانه", "url": reverse("secretariat:online_request_template_list")})
        tiles.append({"label": "بازه ویرایش عکس اعضا", "description": "تنظیم بازه زمانی مجاز برای تغییر تصویر پروفایل", "url": reverse("accounts:profile_photo_windows")})
    if _has(user, "auditlog.view_auditlog_sensitive"):
        tiles.append({"label": "گزارش رویدادهای سیستمی", "description": "مشاهده سوابق غیرقابل‌ویرایش فعالیت‌ها", "url": reverse("auditlog:event_list")})
    if user.is_superuser:
        tiles.append({"label": "ماتریس دسترسی‌ها", "description": "مدیریت مجوزهای گروه‌ها و کارکنان", "url": reverse("accounts:staff_permissions")})
        tiles.append({"label": "سوابق کدهای یک‌بارمصرف", "description": "مشاهده وضعیت و زمان اعتبار OTP بدون نمایش هش کد", "url": reverse("accounts:staff_otp_audit")})
        if settings.DEBUG:
            tiles.append({"label": "صندوق پیامک داخلی توسعه", "description": "مشاهده پیامک‌های ثبت‌شده در محیط توسعه؛ فقط خواندنی", "url": reverse("accounts:staff_development_sms")})
    if _has(user, "secretariat.view_letter") or user.is_superuser:
        tiles.append({"label": "پنل دبیرخانه و گردش نامه", "description": "ثبت، ارجاع و پیگیری نامه‌ها و ابلاغ‌های جاری در رابط عملیاتی دبیرخانه", "url": reverse("secretariat:dashboard")})

    return render(request, "accounts/staff_management_home.html", {"tiles": tiles})


# ---------------------------------------------------------------------------
# Association and organizational units
# ---------------------------------------------------------------------------

@login_required
def staff_association_list(request):
    _require_any(request.user, "organizations.view_association", "organizations.change_association")
    queryset = Association.objects.order_by("name")
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(Q(name__icontains=search) | Q(code__icontains=search))
    rows = []
    for association in queryset:
        rows.append({
            "cells": [association.name, association.code, "فعال" if association.is_active else "غیرفعال", association.units.count()],
            "url": reverse("accounts:staff_association_edit", args=(association.pk,)) if _has(request.user, "organizations.change_association") else None,
            "actions": [],
        })
    actions = []
    if _has(request.user, "organizations.add_association"):
        actions.append({"label": "افزودن کانون", "url": reverse("accounts:staff_association_create")})
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "ساختار کانون",
        "page_subtitle": "مشخصات کانون‌های ثبت‌شده در سامانه",
        "table_headers": ["نام کانون", "کد", "وضعیت", "تعداد واحدها"],
        "table_rows": rows,
        "actions": actions,
        "search": search,
        "empty_message": "کانونی برای نمایش وجود ندارد.",
    })


@login_required
@require_http_methods(["GET", "POST"])
def staff_association_create(request):
    _require(request.user, "organizations.add_association")
    form = AssociationManagementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "کانون با موفقیت ثبت شد.")
        return redirect("accounts:staff_associations")
    return _render_form(request, form=form, title="ثبت کانون جدید", back_url=reverse("accounts:staff_associations"))


@login_required
@require_http_methods(["GET", "POST"])
def staff_association_edit(request, pk):
    _require(request.user, "organizations.change_association")
    association = get_object_or_404(Association, pk=pk)
    form = AssociationManagementForm(request.POST or None, instance=association)
    if request.method == "POST" and form.is_valid():
        wants_deactivation = association.is_active and not form.cleaned_data["is_active"]
        if wants_deactivation:
            has_history = any((
                association.units.exists(),
                association.staff_memberships.exists(),
                association.member_association_memberships.exists(),
                OrganizationalAppointment.objects.filter(association=association).exists(),
                AssociationLeadershipAssignment.objects.filter(association=association).exists(),
            ))
            if has_history:
                form.add_error("is_active", "به دلیل وجود سوابق سازمانی یا حرفه‌ای مرتبط، غیرفعال‌سازی این کانون از پنل روزمره مجاز نیست.")
        if not form.errors:
            form.save()
            messages.success(request, "اطلاعات کانون به‌روزرسانی شد.")
            return redirect("accounts:staff_associations")
    return _render_form(request, form=form, title="ویرایش مشخصات کانون", back_url=reverse("accounts:staff_associations"))


@login_required
def staff_org_unit_list(request):
    _require_any(request.user, "organizations.view_organizationalunit", "organizations.change_organizationalunit")
    queryset = OrganizationalUnit.objects.select_related("association", "parent").order_by("association__name", "name")
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(Q(name__icontains=search) | Q(code__icontains=search) | Q(association__name__icontains=search))
    status = request.GET.get("status")
    if status == "active":
        queryset = queryset.filter(is_active=True)
    elif status == "inactive":
        queryset = queryset.filter(is_active=False)
    page_obj = Paginator(queryset, 30).get_page(request.GET.get("page"))
    rows = []
    for unit in page_obj.object_list:
        rows.append({
            "cells": [unit.name, unit.code, unit.association.name, unit.parent.name if unit.parent_id else "—", unit.get_unit_type_display(), "فعال" if unit.is_active else "غیرفعال", "بله" if unit.is_routable else "خیر"],
            "url": reverse("accounts:staff_org_unit_edit", args=(unit.pk,)) if _has(request.user, "organizations.change_organizationalunit") else None,
            "actions": [{"label": "غیرفعال‌سازی", "url": reverse("accounts:staff_org_unit_deactivate", args=(unit.pk,)), "post": True}] if unit.is_active and _has(request.user, "organizations.change_organizationalunit") else [],
        })
    actions = []
    if _has(request.user, "organizations.add_organizationalunit"):
        actions.append({"label": "افزودن واحد سازمانی", "url": reverse("accounts:staff_org_unit_create")})
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "واحدهای سازمانی",
        "page_subtitle": "ساختار درختی واحدها و قابلیت ارجاع در گردش نامه",
        "table_headers": ["نام واحد", "کد", "کانون", "واحد بالادستی", "نوع", "وضعیت", "قابل ارجاع"],
        "table_rows": rows,
        "actions": actions,
        "empty_message": "واحدی با این مشخصات پیدا نشد.",
        "search": search,
        "page_obj": page_obj,
        "show_unit_filters": True,
    })


@login_required
@require_http_methods(["GET", "POST"])
def staff_org_unit_create(request):
    _require(request.user, "organizations.add_organizationalunit")
    form = OrganizationalUnitManagementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            create_organizational_unit(
                association_id=data["association"].pk,
                name=data["name"],
                code=data["code"],
                parent_id=data["parent"].pk if data.get("parent") else None,
                unit_type=data["unit_type"],
                is_routable=data["is_routable"],
            )
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, " ".join(exc.messages) if isinstance(exc, ValidationError) else "کد واحد تکراری یا ناسازگار است.")
        else:
            messages.success(request, "واحد سازمانی ایجاد شد.")
            return redirect("accounts:staff_org_units")
    return _render_form(request, form=form, title="ایجاد واحد سازمانی", back_url=reverse("accounts:staff_org_units"))


@login_required
@require_http_methods(["GET", "POST"])
def staff_org_unit_edit(request, pk):
    _require(request.user, "organizations.change_organizationalunit")
    unit = get_object_or_404(OrganizationalUnit.objects.select_related("association"), pk=pk)
    form = OrganizationalUnitManagementForm(request.POST or None, instance=unit)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["association"].pk != unit.association_id or form.cleaned_data["code"] != unit.code:
            form.add_error(None, "کانون و کد واحد پس از ایجاد، در این پنل قابل تغییر نیستند تا ارجاعات تاریخی آسیب نبینند.")
        else:
            try:
                with transaction.atomic():
                    updated = form.save(commit=False)
                    updated.association_id = unit.association_id
                    updated.code = unit.code
                    updated.is_active = unit.is_active
                    updated.full_clean()
                    updated.save()
            except (ValidationError, IntegrityError) as exc:
                form.add_error(None, " ".join(exc.messages) if isinstance(exc, ValidationError) else "تغییرات با محدودیت داده‌ای تعارض دارد.")
            else:
                messages.success(request, "واحد سازمانی به‌روزرسانی شد.")
                return redirect("accounts:staff_org_units")
    return _render_form(request, form=form, title="ویرایش واحد سازمانی", back_url=reverse("accounts:staff_org_units"))


@login_required
@require_POST
def staff_org_unit_deactivate(request, pk):
    _require(request.user, "organizations.change_organizationalunit")
    unit = get_object_or_404(OrganizationalUnit, pk=pk)
    if unit.organizational_appointments.filter(ended_at__isnull=True).exists():
        messages.error(request, "تا زمانی که برای این واحد انتصاب سازمانیِ خاتمه‌نیافته وجود دارد، غیرفعال‌سازی مجاز نیست.")
        return redirect("accounts:staff_org_units")
    try:
        deactivate_organizational_unit(unit_id=unit.pk)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, f"واحد «{unit.name}» غیرفعال شد.")
    return redirect("accounts:staff_org_units")


# ---------------------------------------------------------------------------
# Staff employment and unit assignments
# ---------------------------------------------------------------------------

@login_required
def staff_membership_list(request):
    _require_any(request.user, "organizations.view_staffmembership", "organizations.change_staffmembership")
    queryset = _staff_memberships_queryset()
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(user__username__icontains=search)
            | Q(user__first_name__icontains=search)
            | Q(user__last_name__icontains=search)
            | Q(user__mobile__icontains=search)
            | Q(employee_number__icontains=search)
        )
    status = request.GET.get("status")
    if status in (StaffMembership.Status.ACTIVE, StaffMembership.Status.INACTIVE):
        queryset = queryset.filter(status=status)
    page_obj = Paginator(queryset, 30).get_page(request.GET.get("page"))
    rows = []
    can_view_assignments = any(_has(request.user, perm) for perm in (
        "organizations.view_unitassignment",
        "organizations.add_unitassignment",
        "organizations.change_unitassignment",
    ))
    for membership in page_obj.object_list:
        active_units = [a.unit.name for a in membership.assignments.all() if a.is_active] if can_view_assignments else []
        label = membership.user.get_full_name() or membership.user.get_username()
        rows.append({
            "cells": [label, membership.employee_number or "—", membership.association.name, membership.get_status_display(), membership.joined_at, membership.ended_at or "—", "، ".join(active_units) or "—"],
            "url": reverse("accounts:staff_membership_detail", args=(membership.pk,)),
            "actions": [],
        })
    actions = []
    if _has(request.user, "organizations.add_staffmembership") and _has(request.user, "organizations.add_unitassignment"):
        actions.append({"label": "ثبت کارمند", "url": reverse("accounts:staff_membership_create")})
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "کارکنان کانون",
        "page_subtitle": "پرونده همکاری، شماره پرسنلی، وضعیت و انتساب‌های جاری در واحدها",
        "table_headers": ["نام کارمند", "شماره پرسنلی", "کانون", "وضعیت همکاری", "شروع همکاری", "پایان همکاری", "واحدهای فعال"],
        "table_rows": rows,
        "actions": actions,
        "empty_message": "پرونده کارمندی پیدا نشد.",
        "search": search,
        "page_obj": page_obj,
        "show_status_filters": True,
    })


@login_required
@require_http_methods(["GET", "POST"])
def staff_membership_create(request):
    _require_any(request.user, "organizations.add_staffmembership", "organizations.add_unitassignment")
    if not (_has(request.user, "organizations.add_staffmembership") and _has(request.user, "organizations.add_unitassignment")):
        raise PermissionDenied("برای ثبت کارمند، مجوز ایجاد عضویت و انتساب سازمانی لازم است.")
    form = EmployeeOnboardingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["operation"] == "new_account" and not _has(request.user, "accounts.add_user"):
            form.add_error("operation", "برای ساخت حساب جدید، مجوز افزودن کاربر لازم است.")
        else:
            try:
                with transaction.atomic():
                    membership = EmployeeManagementAdminMixin()._apply_employee_management(request, form)
            except ValidationError as exc:
                form.add_error(None, " ".join(exc.messages))
            except IntegrityError:
                form.add_error(None, "ثبت اطلاعات به دلیل تداخل یا محدودیت داده‌ای انجام نشد؛ اطلاعات فعلی تغییر نکرد.")
            else:
                messages.success(request, f"پرونده همکاری «{membership.user.get_full_name() or membership.user.username}» ثبت شد.")
                return redirect("accounts:staff_membership_detail", pk=membership.pk)
    return _render_form(
        request,
        form=form,
        title="ثبت کارمند",
        back_url=reverse("accounts:staff_memberships"),
        help_text="در ثبت اولیه فقط واحد اصلی و نقش کارمند در همان واحد تعیین می‌شود. برای افزودن واحدهای دیگر یا مسئولیت در واحد دیگر، پس از ثبت به صفحه جزئیات کارمند بروید.",
    )


@login_required
def staff_membership_detail(request, pk):
    _require_any(request.user, "organizations.view_staffmembership", "organizations.change_staffmembership")
    membership = get_object_or_404(_staff_memberships_queryset(), pk=pk)
    can_view_assignments = any(_has(request.user, perm) for perm in (
        "organizations.view_unitassignment",
        "organizations.add_unitassignment",
        "organizations.change_unitassignment",
    ))
    assignments = membership.assignments.select_related("unit").order_by("-is_active", "-is_primary", "-started_at", "-pk") if can_view_assignments else UnitAssignment.objects.none()
    appointment_permissions = (
        "organizations.view_organizational_appointments",
        "organizations.view_organizational_appointment_history",
        "organizations.assign_organizational_appointments",
        "organizations.end_organizational_appointments",
    )
    can_view_appointments = any(_has(request.user, permission) for permission in appointment_permissions)
    appointments = OrganizationalAppointment.objects.filter(staff_membership=membership).select_related("position", "unit").order_by("-started_at", "-pk") if can_view_appointments else OrganizationalAppointment.objects.none()
    can_view_appointment_history = _has(request.user, "organizations.view_organizational_appointment_history")
    if can_view_appointments and not can_view_appointment_history:
        appointments = appointments.filter(ended_at__isnull=True)
    if can_view_appointments:
        for appointment in appointments:
            appointment.staff_ui_status = (
                "پایان‌یافته" if appointment.ended_at
                else "آینده" if appointment.started_at > timezone.localdate()
                else "فعال"
            )
    can_add_assignments = _has(request.user, "organizations.add_unitassignment")
    can_change_assignments = _has(request.user, "organizations.change_unitassignment")
    can_deactivate = _has(request.user, "organizations.change_staffmembership") and membership.status == StaffMembership.Status.ACTIVE
    return render(request, "accounts/staff_membership_detail.html", {
        "membership": membership,
        "assignments": assignments,
        "appointments": appointments,
        "can_view_assignments": can_view_assignments,
        "can_add_assignments": can_add_assignments,
        "can_change_assignments": can_change_assignments,
        "can_view_appointments": can_view_appointments,
        "can_deactivate": can_deactivate,
        "assignment_create_url": reverse("accounts:staff_unit_assignment_create") + f"?membership={membership.pk}",
        "deactivate_url": reverse("accounts:staff_membership_deactivate", args=(membership.pk,)),
        "edit_url": reverse("accounts:staff_membership_edit", args=(membership.pk,)) if _has(request.user, "organizations.change_staffmembership") else None,
        "can_view_appointment_history": can_view_appointment_history,
    })


@login_required
@require_http_methods(["GET", "POST"])
def staff_membership_edit(request, pk):
    _require(request.user, "organizations.change_staffmembership")
    membership = get_object_or_404(_staff_memberships_queryset(), pk=pk)
    form = StaffMembershipManagementForm(request.POST or None, instance=membership)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        # The account and association are intentionally immutable in the staff UI.
        updated.user_id = membership.user_id
        updated.association_id = membership.association_id
        updated.status = membership.status
        updated.ended_at = membership.ended_at
        try:
            updated.full_clean()
            updated.save(update_fields=("employee_number", "joined_at"))
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
        except IntegrityError:
            form.add_error("employee_number", "این شماره پرسنلی قبلاً در همین کانون ثبت شده است.")
        else:
            messages.success(request, "اطلاعات پایه همکاری به‌روزرسانی شد.")
            return redirect("accounts:staff_membership_detail", pk=membership.pk)
    return _render_form(request, form=form, title="ویرایش اطلاعات همکاری", back_url=reverse("accounts:staff_membership_detail", args=(membership.pk,)), help_text="حساب کاربری و کانون محل عضویت برای جلوگیری از جابه‌جایی سوابق قابل تغییر نیستند.")


@login_required
@require_http_methods(["GET", "POST"])
# HMB_EMPLOYEE_ONBOARDING_SIMPLIFICATION_V1
def staff_unit_assignment_create(request):
    _require(request.user, "organizations.add_unitassignment")
    initial = {}
    membership_id = request.GET.get("membership") or request.POST.get("membership")
    if membership_id and str(membership_id).isdigit():
        initial["membership"] = int(membership_id)
    membership = None
    if membership_id:
        if not str(membership_id).isdigit():
            raise PermissionDenied("شناسه پرونده کارمند معتبر نیست.")
        membership = get_object_or_404(_staff_memberships_queryset(), pk=int(membership_id))
        if (
            membership.status != StaffMembership.Status.ACTIVE
            or membership.ended_at is not None
            or not membership.user.is_active
            or not membership.association.is_active
        ):
            messages.error(request, "برای همکاری پایان‌یافته امکان افزودن انتساب جدید وجود ندارد.")
            return redirect("accounts:staff_membership_detail", pk=membership.pk)
        initial["membership"] = membership.pk

    form = UnitAssignmentManagementForm(request.POST or None, initial=initial, membership=membership)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            assignment = assign_staff_to_unit(
                membership_id=data["membership"].pk,
                unit_id=data["unit"].pk,
                title=data.get("title") or "",
                role=data["role"],
                is_primary=data.get("is_primary", False) if data["role"] == UnitAssignment.Role.STAFF else False,
                started_at=data["started_at"],
            )
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
        except IntegrityError:
            form.add_error(None, "این انتساب با یک رکورد فعال دیگر تعارض دارد.")
        else:
            messages.success(request, "واحد یا مسئولیت اضافی برای کارمند ثبت شد." if membership else "انتساب سازمانی ثبت شد.")
            return redirect("accounts:staff_membership_detail", pk=assignment.membership_id)

    return _render_form(
        request,
        form=form,
        title="افزودن واحد یا مسئولیت اضافی" if membership else "افزودن انتساب سازمانی",
        back_url=reverse("accounts:staff_membership_detail", args=(membership.pk,)) if membership else reverse("accounts:staff_memberships"),
        help_text="کارمند از پرونده فعلی ثابت شده است. برای تغییر واحد اصلی از گزینه انتقال واحد اصلی استفاده کنید." if membership else "انتساب جدید کارمند را ثبت کنید.",
    )


@login_required
@require_POST
def staff_unit_assignment_title_update(request, pk):
    _require(request.user, "organizations.change_unitassignment")
    assignment = get_object_or_404(UnitAssignment.objects.select_related("membership"), pk=pk)
    form = UnitAssignmentTitleForm(request.POST)
    if not assignment.is_active:
        messages.error(request, "عنوان انتساب پایان‌یافته برای حفظ تاریخچه قابل تغییر نیست.")
    elif form.is_valid():
        assignment.title = (form.cleaned_data.get("title") or "").strip()
        try:
            assignment.full_clean()
            assignment.save(update_fields=("title",))
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "عنوان مسئولیت به‌روزرسانی شد.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("accounts:staff_membership_detail", pk=assignment.membership_id)


@login_required
@require_http_methods(["GET", "POST"])
def staff_primary_assignment_transfer(request, membership_id):
    _require(request.user, "organizations.change_unitassignment")
    membership = get_object_or_404(_staff_memberships_queryset(), pk=membership_id)
    form = PrimaryAssignmentTransferForm(request.POST or None, membership=membership)
    if request.method == "POST" and form.is_valid():
        try:
            transfer_primary_assignment(
                membership_id=membership.pk,
                unit_id=form.cleaned_data["unit"].pk,
                title=form.cleaned_data.get("title") or "",
                effective_date=form.cleaned_data["effective_date"],
            )
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
        else:
            messages.success(request, "واحد اصلی کارمند با ثبت سابقه انتقال به‌روزرسانی شد.")
            return redirect("accounts:staff_membership_detail", pk=membership.pk)
    return _render_form(request, form=form, title="انتقال واحد اصلی کارمند", back_url=reverse("accounts:staff_membership_detail", args=(membership.pk,)))


@login_required
@require_POST
def staff_unit_assignment_end(request, pk):
    _require(request.user, "organizations.change_unitassignment")
    assignment = get_object_or_404(UnitAssignment.objects.select_related("membership"), pk=pk)
    form = ActionDateForm(request.POST, label="تاریخ پایان انتساب")
    if form.is_valid():
        try:
            end_unit_assignment(assignment_id=assignment.pk, ended_at=form.cleaned_data.get("effective_date") or None)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "انتساب پایان یافت و سابقه آن حفظ شد.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("accounts:staff_membership_detail", pk=assignment.membership_id)


@login_required
@require_POST
def staff_membership_deactivate(request, pk):
    _require(request.user, "organizations.change_staffmembership")
    membership = get_object_or_404(StaffMembership, pk=pk)
    form = ActionDateForm(request.POST, label="تاریخ پایان همکاری")
    if form.is_valid():
        try:
            deactivate_staff_membership(membership_id=membership.pk, ended_at=form.cleaned_data.get("effective_date") or None)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "همکاری پایان یافت؛ انتساب‌ها و مسئولیت‌های فعال نیز طبق سرویس سازمانی خاتمه یافتند و تاریخچه حفظ شد.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("accounts:staff_membership_detail", pk=membership.pk)


# ---------------------------------------------------------------------------
# Position definitions and organizational appointments
# ---------------------------------------------------------------------------

@login_required
def staff_org_position_list(request):
    # HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: the position catalog is for lawyers/trainees.
    _require_any(request.user, "organizations.view_organizationalposition", "organizations.manage_organizational_positions")
    queryset = OrganizationalPosition.objects.filter(allow_members=True).select_related("association").order_by("association__name", "title")
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(Q(title__icontains=search) | Q(association__name__icontains=search))
    rows = []
    for position in queryset:
        rows.append({
            "cells": [position.title, position.association.name, position.get_scope_display(), position.get_unit_type_display() or "—", position.max_active_holders if position.max_active_holders is not None else "بدون محدودیت", "فعال" if position.is_active else "غیرفعال"],
            "url": reverse("accounts:staff_org_position_edit", args=(position.pk,)) if _has(request.user, "organizations.manage_organizational_positions") else None,
            "actions": [{"label": "غیرفعال‌سازی", "url": reverse("accounts:staff_org_position_deactivate", args=(position.pk,)), "post": True}] if position.is_active and _has(request.user, "organizations.manage_organizational_positions") else [],
        })
    actions = []
    if _has(request.user, "organizations.manage_organizational_positions"):
        actions.append({"label": "تعریف سمت جدید", "url": reverse("accounts:staff_org_position_create")})
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "تعریف سمت‌های تشکیلاتی",
        "page_subtitle": "تعریف سمت‌های تشکیلاتی ویژه وکلا و کارآموزان، محدوده، نوع واحد و ظرفیت مجاز",
        "table_headers": ["عنوان سمت", "کانون", "محدوده", "نوع واحد", "ظرفیت", "وضعیت"],
        "table_rows": rows, "actions": actions, "empty_message": "سمتی تعریف نشده است.", "search": search,
    })


@login_required
@require_http_methods(["GET", "POST"])
def staff_org_position_create(request):
    _require(request.user, "organizations.manage_organizational_positions")
    form = OrganizationalPositionManagementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        position = form.save(commit=False)
        try:
            position.full_clean()
            position.save()
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, " ".join(exc.messages) if isinstance(exc, ValidationError) else "ثبت سمت به‌دلیل تداخل داده‌ای انجام نشد. دوباره تلاش کنید.")
        else:
            messages.success(request, "سمت سازمانی تعریف شد.")
            return redirect("accounts:staff_org_positions")
    return _render_form(request, form=form, title="تعریف سمت سازمانی", back_url=reverse("accounts:staff_org_positions"))


@login_required
@require_http_methods(["GET", "POST"])
def staff_org_position_edit(request, pk):
    _require(request.user, "organizations.manage_organizational_positions")
    position = get_object_or_404(OrganizationalPosition, pk=pk)
    form = OrganizationalPositionManagementForm(request.POST or None, instance=position)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        try:
            updated.full_clean()
            updated.save()
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, " ".join(exc.messages) if isinstance(exc, ValidationError) else "تغییرات با محدودیت داده‌ای تعارض دارد.")
        else:
            messages.success(request, "تنظیمات سمت سازمانی به‌روزرسانی شد.")
            return redirect("accounts:staff_org_positions")
    return _render_form(request, form=form, title="ویرایش تنظیمات سمت", back_url=reverse("accounts:staff_org_positions"), help_text="کانون، محدوده و نوع واحد پس از ایجاد قابل تغییر نیستند. برای توقف استفاده از سمت، آن را غیرفعال کنید.")


@login_required
@require_POST
def staff_org_position_deactivate(request, pk):
    _require(request.user, "organizations.manage_organizational_positions")
    position = get_object_or_404(OrganizationalPosition, pk=pk)
    if position.appointments.filter(ended_at__isnull=True).exists():
        messages.error(request, "ابتدا باید مسئولیت‌های فعال و آینده این سمت خاتمه یا تعیین تکلیف شوند.")
        return redirect("accounts:staff_org_positions")
    position.is_active = False
    try:
        position.full_clean()
        position.save(update_fields=("is_active", "updated_at"))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, f"سمت «{position.title}» غیرفعال شد؛ سوابق انتصاب باقی ماند.")
    return redirect("accounts:staff_org_positions")


@login_required
def staff_org_appointment_list(request):
    _require_any(
        request.user,
        "organizations.view_organizational_appointments",
        "organizations.view_organizational_appointment_history",
        "organizations.assign_organizational_appointments",
        "organizations.end_organizational_appointments",
    )
    queryset = OrganizationalAppointment.objects.select_related(
        "association", "unit", "position",
        "member_association_membership__member_profile__user",
        "staff_membership__user",
    ).order_by("-started_at", "-pk")
    can_history = _has(request.user, "organizations.view_organizational_appointment_history")
    if not can_history:
        queryset = queryset.filter(ended_at__isnull=True)
    status = request.GET.get("status")
    if status == "active":
        queryset = queryset.filter(ended_at__isnull=True)
    elif status == "ended" and can_history:
        queryset = queryset.filter(ended_at__isnull=False)
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(position_title_snapshot__icontains=search)
            | Q(staff_membership__user__first_name__icontains=search)
            | Q(staff_membership__user__last_name__icontains=search)
            | Q(member_association_membership__member_profile__first_name__icontains=search)
            | Q(member_association_membership__member_profile__last_name__icontains=search)
        )
    page_obj = Paginator(queryset, 30).get_page(request.GET.get("page"))
    rows = []
    for appointment in page_obj.object_list:
        person = appointment.user
        person_name = (person.get_full_name() or person.get_username()) if person else "—"
        rows.append({
            "cells": [
                person_name,
                appointment.position_title_snapshot,
                appointment.association.name,
                appointment.unit.name if appointment.unit_id else "سطح کانون",
                appointment.started_at,
                appointment.ended_at or ("آینده" if appointment.started_at > timezone.localdate() else "فعال"),
            ],
            "url": None,
            "actions": [{"label": "خاتمه مسئولیت", "url": reverse("accounts:staff_org_appointment_end", args=(appointment.pk,)), "post": True}] if appointment.ended_at is None and _has(request.user, "organizations.end_organizational_appointments") else [],
        })
    actions = []
    if _has(request.user, "organizations.assign_organizational_appointments"):
        actions.append({"label": "ثبت انتصاب جدید", "url": reverse("accounts:staff_org_appointment_create")})
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "انتصاب‌های تشکیلاتی اعضا",
        "page_subtitle": "انتصاب تشکیلاتی وکلا و کارآموزان؛ سوابق قدیمی کارکنان فقط برای حفظ تاریخچه نمایش داده می‌شود",
        "table_headers": ["شخص", "سمت", "کانون", "محدوده", "شروع", "پایان / وضعیت"],
        "table_rows": rows, "actions": actions, "empty_message": "انتصابی برای نمایش وجود ندارد.",
        "search": search, "page_obj": page_obj, "show_appointment_filters": can_history,
    })




# HMB_ORG_MEMBER_APPOINTMENT_SEARCH_V1
@login_required
@require_GET
def staff_org_member_search(request):
    """Permission-scoped autocomplete for active lawyers and trainees."""
    _require(request.user, "organizations.assign_organizational_appointments")

    raw_query = (request.GET.get("q") or "").strip()[:80]
    digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    query = raw_query.translate(digit_map).replace("ي", "ی").replace("ك", "ک")
    if len(query) < 2:
        return JsonResponse({"results": [], "message": "برای جست‌وجو حداقل دو نویسه وارد کنید."})

    active_associations = Association.objects.filter(is_active=True)
    association_raw = (request.GET.get("association") or "").strip()
    if association_raw:
        try:
            association_id = int(association_raw)
        except (TypeError, ValueError):
            return JsonResponse({"results": [], "message": "کانون انتخاب‌شده معتبر نیست."})
        active_associations = active_associations.filter(pk=association_id)
    elif active_associations.count() == 1:
        association_id = active_associations.values_list("pk", flat=True).first()
        active_associations = active_associations.filter(pk=association_id)
    else:
        return JsonResponse({"results": [], "message": "ابتدا کانون را انتخاب کنید."})

    if not active_associations.exists():
        return JsonResponse({"results": [], "message": "کانون فعال انتخاب‌شده پیدا نشد."})

    members = MemberAssociationMembership.objects.filter(
        association__in=active_associations,
        ended_at__isnull=True,
        association__is_active=True,
        member_profile__membership_status="active",
        member_profile__user__is_active=True,
    ).select_related("member_profile", "member_profile__user")

    searchable_fields = (
        "member_profile__first_name",
        "member_profile__last_name",
        "member_profile__previous_first_name",
        "member_profile__previous_last_name",
        "member_profile__license_number",
        "member_profile__national_code",
        "member_profile__user__first_name",
        "member_profile__user__last_name",
        "member_profile__user__mobile",
        "member_profile__user__username",
    )
    for term in (part for part in query.split() if part):
        condition = Q()
        for field_name in searchable_fields:
            condition |= Q(**{f"{field_name}__icontains": term})
        members = members.filter(condition)

    results = []
    for membership in members.order_by(
        "member_profile__last_name", "member_profile__first_name", "pk"
    )[:20]:
        profile = membership.member_profile
        name = f"{profile.first_name or ''} {profile.last_name or ''}".strip()
        if not name:
            name = profile.user.get_full_name().strip() or profile.user.get_username()
        detail = [profile.get_member_type_display()]
        if profile.license_number:
            detail.append(f"شماره پرونده/پروانه {profile.license_number}")
        results.append({
            "id": membership.pk,
            "label": name,
            "detail": " | ".join(detail),
            "display": " — ".join([name, " | ".join(detail)]),
            "member_type": profile.member_type,
        })
    return JsonResponse({"results": results})


@login_required
@require_http_methods(["GET", "POST"])
def staff_org_appointment_create(request):
    # HMB_ORG_MEMBER_APPOINTMENT_MULTISELECT_V5: all selected members are assigned atomically.
    _require(request.user, "organizations.assign_organizational_appointments")
    form = OrganizationalAppointmentManagementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            created_appointments = []
            with transaction.atomic():
                for membership in data["member_association_memberships"]:
                    appointment = assign_appointment(
                        actor=request.user,
                        association_id=data["association"].pk,
                        position_id=data["position"].pk,
                        member_association_membership_id=membership.pk,
                        staff_membership_id=None,
                        unit_id=data["unit"].pk if data.get("unit") else None,
                        started_at=data["started_at"],
                        notes=data.get("notes") or "",
                    )
                    created_appointments.append(appointment)
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
        except IntegrityError:
            form.add_error(None, "ثبت گروهی انجام نشد؛ یکی از انتصاب‌ها با مسئولیت فعال دیگری تعارض دارد.")
        else:
            count = len(created_appointments)
            title = created_appointments[0].position_title_snapshot
            messages.success(request, f"سمت «{title}» برای {count} نفر با موفقیت ثبت شد.")
            return redirect("accounts:staff_org_appointments")
    return _render_form(request, form=form, title="ثبت انتصاب سازمانی", back_url=reverse("accounts:staff_org_appointments"), help_text="می‌توانید چند وکیل یا کارآموز را جست‌وجو و انتخاب کنید؛ ثبت همه انتصاب‌ها یک‌جا و با کنترل ظرفیت انجام می‌شود.")


@login_required
@require_POST
def staff_org_appointment_end(request, pk):
    _require(request.user, "organizations.end_organizational_appointments")
    appointment = get_object_or_404(OrganizationalAppointment, pk=pk)
    form = ActionDateForm(request.POST, label="تاریخ پایان مسئولیت")
    if form.is_valid():
        try:
            end_appointment(actor=request.user, appointment_id=appointment.pk, ended_at=form.cleaned_data.get("effective_date") or None)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "مسئولیت خاتمه یافت و سابقه انتصاب حفظ شد.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("accounts:staff_org_appointments")


# ---------------------------------------------------------------------------
# Superuser-only legacy association leadership and receptionist setting
# ---------------------------------------------------------------------------

@login_required
def staff_org_leadership_list(request):
    # HMB_ASSOCIATION_LEADERSHIP_SEPARATION_V1
    if not request.user.is_superuser:
        raise PermissionDenied("مدیریت مسئولیت‌های مدیریتی کانون فقط در اختیار ابرمدیر است.")
    queryset = AssociationLeadershipAssignment.objects.select_related("association", "membership__user").order_by("-started_at", "-pk")
    rows = []
    for item in queryset:
        rows.append({
            "cells": [
                item.association.name,
                item.membership.user.get_full_name() or item.membership.user.username,
            ("رئیس کانون (سابقه قدیمی)" if item.role == AssociationLeadershipAssignment.Role.PRESIDENT else item.get_role_display()),
            item.started_at,
                item.ended_at or ("آینده" if item.started_at > timezone.localdate() else "فعال"),
            ],
            "url": None,
            "actions": [{"label": "خاتمه مسئولیت", "url": reverse("accounts:staff_org_leadership_end", args=(item.pk,)), "post": True}] if item.ended_at is None else [],
        })
    return _render_list(
        request,
        title="مسئولیت‌های مدیریتی کانون",
        subtitle="این بخش فقط برای ثبت مسئولیت مدیر داخلی کارمند است. سوابق قدیمی رئیس کانون صرفاً برای تاریخچه حفظ شده‌اند؛ انتصاب جدید رئیس کانون از بخش انتصاب تشکیلاتی اعضا ثبت می‌شود.",
        headers=["کانون", "کارمند", "مسئولیت", "شروع", "پایان / وضعیت"],
        rows=rows,
        actions=[{"label": "ثبت مسئولیت مدیریتی", "url": reverse("accounts:staff_org_leadership_create")}],
    )


@login_required
@require_http_methods(["GET", "POST"])
def staff_org_leadership_create(request):
    if not request.user.is_superuser:
        raise PermissionDenied("ثبت مسئولیت مدیریتی کانون فقط در اختیار ابرمدیر است.")
    form = AssociationLeadershipManagementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            assign_association_leadership_role(
                association_id=data["association"].pk,
                membership_id=data["membership"].pk,
                role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
                started_at=data["started_at"],
            )
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, " ".join(exc.messages) if isinstance(exc, ValidationError) else "این مسئولیت با یک انتصاب فعال تعارض دارد.")
        else:
            messages.success(request, "مسئولیت مدیریتی کانون ثبت شد.")
            return redirect("accounts:staff_org_leadership")
    return _render_form(request, form=form, title="ثبت مسئولیت مدیر داخلی کانون", back_url=reverse("accounts:staff_org_leadership"), help_text="این بخش فقط برای انتخاب کارمند و ثبت مسئولیت مدیر داخلی کانون است. رئیس کانون باید از بخش «انتصاب‌های تشکیلاتی اعضا» و با انتخاب وکیل ثبت شود.")


@login_required
@require_POST
def staff_org_leadership_end(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied("خاتمه مسئولیت مدیریتی کانون فقط در اختیار ابرمدیر است.")
    item = get_object_or_404(AssociationLeadershipAssignment, pk=pk)
    form = ActionDateForm(request.POST, label="تاریخ پایان مسئولیت")
    if form.is_valid():
        try:
            end_association_leadership_role(assignment_id=item.pk, ended_at=form.cleaned_data.get("effective_date") or None)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "مسئولیت خاتمه یافت و تاریخچه حفظ شد.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("accounts:staff_org_leadership")


@login_required
def staff_reception_setting_list(request):
    can_view = any(_has(request.user, permission) for permission in (
        "secretariat.view_onlinerequestreceptionsetting",
        "secretariat.change_onlinerequestreceptionsetting",
    ))
    can_add = _has(request.user, "secretariat.add_onlinerequestreceptionsetting")
    _require_any(
        request.user,
        "secretariat.view_onlinerequestreceptionsetting",
        "secretariat.add_onlinerequestreceptionsetting",
        "secretariat.change_onlinerequestreceptionsetting",
    )
    settings_qs = OnlineRequestReceptionSetting.objects.select_related(
        "association", "receptionist", "updated_by"
    ).order_by("association__name")
    rows = []
    if can_view:
        for item in settings_qs:
            rows.append({
                "cells": [item.association.name, item.receptionist.get_full_name() or item.receptionist.username, item.updated_by.get_full_name() if item.updated_by_id else "—", item.updated_at],
                "url": reverse("accounts:staff_reception_setting_edit", args=(item.pk,)) if _has(request.user, "secretariat.change_onlinerequestreceptionsetting") else None,
                "actions": [],
            })
    actions = []
    if can_add and Association.objects.filter(is_active=True).exclude(
        online_request_reception_setting__isnull=False
    ).exists():
        actions.append({"label": "تنظیم مسئول پذیرش برای کانون", "url": reverse("accounts:staff_reception_setting_create")})
    return _render_list(
        request,
        title="مسئول پذیرش درخواست آنلاین",
        subtitle="برای هر کانون یک مسئول پذیرش تعریف می‌شود؛ انتخاب فقط از میان کارکنان دارای انتساب فعال دبیرخانه همان کانون مجاز است.",
        headers=["کانون", "مسئول پذیرش", "آخرین ویرایش‌کننده", "زمان ویرایش"],
        rows=rows,
        actions=actions,
        empty_message="تنظیم قابل مشاهده‌ای وجود ندارد یا هنوز برای کانون‌ها مسئول پذیرش تعریف نشده است.",
    )


@login_required
@require_http_methods(["GET", "POST"])
def staff_reception_setting_create(request):
    _require(request.user, "secretariat.add_onlinerequestreceptionsetting")
    form = OnlineRequestReceptionSettingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        setting = form.save(commit=False)
        setting.updated_by = request.user
        try:
            setting.save()
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, " ".join(exc.messages) if isinstance(exc, ValidationError) else "برای این کانون قبلاً مسئول پذیرش تعریف شده است.")
        else:
            messages.success(request, "مسئول پذیرش درخواست آنلاین ثبت شد؛ همگام‌سازی درخواست‌های باز پس از ثبت تراکنش انجام می‌شود.")
            return redirect("accounts:staff_reception_settings")
    return _render_form(request, form=form, title="تنظیم مسئول پذیرش درخواست آنلاین", back_url=reverse("accounts:staff_reception_settings"))


@login_required
@require_http_methods(["GET", "POST"])
def staff_reception_setting_edit(request, pk):
    _require(request.user, "secretariat.change_onlinerequestreceptionsetting")
    setting = get_object_or_404(OnlineRequestReceptionSetting, pk=pk)
    form = OnlineRequestReceptionSettingForm(request.POST or None, instance=setting)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        updated.updated_by = request.user
        try:
            updated.save()
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
        else:
            messages.success(request, "مسئول پذیرش به‌روزرسانی شد؛ درخواست‌های باز با مسئول جدید همگام‌سازی می‌شوند.")
            return redirect("accounts:staff_reception_settings")
    return _render_form(request, form=form, title="ویرایش مسئول پذیرش درخواست آنلاین", back_url=reverse("accounts:staff_reception_settings"))


# ---------------------------------------------------------------------------
# Read-only technical records that were previously visible only in Admin.
# ---------------------------------------------------------------------------

@login_required
def staff_otp_audit(request):
    if not request.user.is_superuser:
        raise PermissionDenied("مشاهده سوابق OTP فقط در اختیار ابرمدیر است.")
    queryset = OTPCode.objects.select_related("user").order_by("-created_at", "-pk")
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(mobile__icontains=search)
            | Q(user__username__icontains=search)
            | Q(user__first_name__icontains=search)
            | Q(user__last_name__icontains=search)
        )
    page_obj = Paginator(queryset, 50).get_page(request.GET.get("page"))
    rows = []
    now = timezone.now()
    for item in page_obj.object_list:
        rows.append({
            "cells": [
                item.user.get_full_name() or item.user.username,
                item.mobile,
                item.get_status_display(),
                item.attempts,
                item.created_at,
                item.expires_at,
                item.verified_at or "—",
                "منقضی" if item.expires_at <= now else "معتبر تا زمان انقضا",
            ],
            "url": None,
            "actions": [],
        })
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "سوابق کدهای یک‌بارمصرف",
        "page_subtitle": "اطلاعات فقط خواندنی است؛ هش کد هرگز در این صفحه نمایش داده نمی‌شود.",
        "table_headers": ["کاربر", "موبایل مقصد", "وضعیت", "تلاش ناموفق", "ایجاد", "انقضا", "تأیید", "اعتبار"],
        "table_rows": rows,
        "actions": [],
        "empty_message": "سابقه‌ای برای نمایش وجود ندارد.",
        "search": search,
        "page_obj": page_obj,
    })


@login_required
def staff_development_sms(request):
    if not (settings.DEBUG and request.user.is_superuser):
        raise PermissionDenied("صندوق پیامک داخلی فقط در محیط توسعه و برای ابرمدیر قابل مشاهده است.")
    DevelopmentSMSMessage.objects.filter(
        is_sensitive=True, expires_at__isnull=False, expires_at__lte=timezone.now()
    ).delete()
    queryset = DevelopmentSMSMessage.objects.select_related("recipient").order_by("-created_at", "-pk")
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(destination_mobile__icontains=search)
            | Q(recipient__username__icontains=search)
            | Q(recipient__first_name__icontains=search)
            | Q(recipient__last_name__icontains=search)
            | Q(message__icontains=search)
        )
    page_obj = Paginator(queryset, 50).get_page(request.GET.get("page"))
    rows = []
    now = timezone.now()
    for item in page_obj.object_list:
        content = item.message
        if item.is_sensitive and item.expires_at and item.expires_at <= now:
            content = "محتوای کد محرمانه به دلیل انقضا پنهان شده است."
        rows.append({
            "cells": [
                item.created_at,
                item.get_kind_display(),
                item.recipient.get_full_name() if item.recipient_id else "—",
                item.destination_mobile,
                content,
                item.transport,
                "بله" if item.is_sensitive else "خیر",
                item.expires_at or "—",
            ],
            "url": None,
            "actions": [],
        })
    return render(request, "accounts/staff_organization_list.html", {
        "page_title": "صندوق کدهای پیامکی ارسال‌شده",
        "page_subtitle": "نسخه محدود و زمان‌دار کدهای پذیرفته‌شده توسط قاصدک؛ فقط ابرمدیر در محیط توسعه.",
        "table_headers": ["زمان", "نوع پیامک", "حساب مرتبط", "شماره مقصد", "متن پیامک", "مسیر", "محرمانه", "انقضا"],
        "table_rows": rows,
        "actions": [],
        "empty_message": "پیامکی در صندوق توسعه ثبت نشده است.",
        "search": search,
        "page_obj": page_obj,
    })

# HMB_GHASEDAK_ADMIN_INBOX_LABEL_V3
