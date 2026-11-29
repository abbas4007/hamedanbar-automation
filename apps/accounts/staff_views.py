import logging

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_http_methods

from apps.members.utils import normalize_member_search_query

from .managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from .staff_forms import StaffAccountForm

logger = logging.getLogger(__name__)
User = get_user_model()
STAFF_GROUP_NAMES = (EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
VIEW_USER_PERMISSION = f"{User._meta.app_label}.view_{User._meta.model_name}"
ADD_USER_PERMISSION = f"{User._meta.app_label}.add_{User._meta.model_name}"
CHANGE_USER_PERMISSION = f"{User._meta.app_label}.change_{User._meta.model_name}"


def _require_permission(user, permission):
    if not user.is_superuser and not user.has_perm(permission):
        raise PermissionDenied


def _managed_staff_queryset(actor):
    """Never expose lawyer accounts or superuser accounts to this UI."""
    queryset = User._default_manager.filter(
        groups__name__in=STAFF_GROUP_NAMES,
        is_superuser=False,
    ).distinct()
    if not actor.is_superuser:
        # A manager may manage employee accounts, not peer managers.
        queryset = queryset.filter(
            groups__name=EMPLOYEES_GROUP_NAME,
            is_staff=False,
        ).exclude(groups__name=MANAGERS_GROUP_NAME)
    return queryset


@login_required
def staff_user_list(request):
    _require_permission(request.user, VIEW_USER_PERMISSION)

    queryset = _managed_staff_queryset(request.user).prefetch_related("groups")
    search = (request.GET.get("q") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(username__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(mobile__icontains=search)
            | Q(member_profile__license_number__icontains=normalize_member_search_query(search))
        )

    role_filter = request.GET.get("role")
    if request.user.is_superuser and role_filter in STAFF_GROUP_NAMES:
        queryset = queryset.filter(groups__name=role_filter)

    paginator = Paginator(queryset.order_by("last_name", "first_name", "pk"), 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "accounts/staff_user_list.html",
        {
            "page_obj": page_obj,
            "search": search,
            "role_filter": role_filter,
            "can_add_staff": request.user.is_superuser or request.user.has_perm(ADD_USER_PERMISSION),
            "is_superuser": request.user.is_superuser,
            "employees_group": EMPLOYEES_GROUP_NAME,
            "managers_group": MANAGERS_GROUP_NAME,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def staff_user_create(request):
    _require_permission(request.user, ADD_USER_PERMISSION)

    if request.method == "POST":
        form = StaffAccountForm(request.POST, actor=request.user)
        if form.is_valid():
            with transaction.atomic():
                user = form.save(commit=False)
                user.mobile = form.cleaned_data.get("mobile") or None
                user.is_active = True
                # Group membership controls staff portal access. Do not grant
                # Django admin or superuser flags through this form.
                user.is_staff = False
                user.is_superuser = False
                user.set_password(form.cleaned_data["password1"])
                user.save()
                role_group, _ = Group.objects.get_or_create(name=form.cleaned_data["role"])
                user.groups.add(role_group)

            logger.info("Staff account created actor_id=%s target_id=%s role=%s", request.user.pk, user.pk, form.cleaned_data["role"])
            messages.success(request, "حساب کارمند با موفقیت ایجاد شد.")
            return redirect("accounts:staff_users")
    else:
        form = StaffAccountForm(actor=request.user)

    return render(
        request,
        "accounts/staff_user_form.html",
        {"form": form, "page_title": "ایجاد حساب سازمانی", "submit_label": "ایجاد حساب", "is_create": True},
    )


@login_required
@require_http_methods(["GET", "POST"])
def staff_user_update(request, pk):
    _require_permission(request.user, CHANGE_USER_PERMISSION)
    target = get_object_or_404(_managed_staff_queryset(request.user), pk=pk)
    if target.pk == request.user.pk:
        raise PermissionDenied("ویرایش حساب خود از این بخش مجاز نیست.")

    if request.method == "POST":
        form = StaffAccountForm(request.POST, instance=target, actor=request.user)
        if form.is_valid():
            with transaction.atomic():
                user = form.save(commit=False)
                user.mobile = form.cleaned_data.get("mobile") or None
                # Preserve any existing Django-admin flag on legacy staff users.
                # New accounts created through this UI are always non-admin users.
                if form.cleaned_data.get("password1"):
                    user.set_password(form.cleaned_data["password1"])
                user.save()

                # Replace only the two core staff-role memberships. Additional
                # feature-specific groups, if configured later, are preserved.
                user.groups.remove(*Group.objects.filter(name__in=STAFF_GROUP_NAMES))
                role_group, _ = Group.objects.get_or_create(name=form.cleaned_data["role"])
                user.groups.add(role_group)

            logger.info("Staff account updated actor_id=%s target_id=%s role=%s", request.user.pk, target.pk, form.cleaned_data["role"])
            messages.success(request, "اطلاعات حساب سازمانی به‌روزرسانی شد.")
            return redirect("accounts:staff_users")
    else:
        form = StaffAccountForm(instance=target, actor=request.user)

    return render(
        request,
        "accounts/staff_user_form.html",
        {"form": form, "page_title": "ویرایش حساب سازمانی", "submit_label": "ذخیره تغییرات", "is_create": False, "target": target},
    )


@login_required
@require_POST
def staff_user_toggle_active(request, pk):
    _require_permission(request.user, CHANGE_USER_PERMISSION)
    target = get_object_or_404(_managed_staff_queryset(request.user), pk=pk)
    if target.pk == request.user.pk or target.is_superuser:
        raise PermissionDenied("تغییر وضعیت این حساب از این بخش مجاز نیست.")

    target.is_active = not target.is_active
    target.save(update_fields=("is_active",))
    state = "فعال" if target.is_active else "غیرفعال"
    logger.info("Staff account status changed actor_id=%s target_id=%s active=%s", request.user.pk, target.pk, target.is_active)
    messages.success(request, f"وضعیت حساب {target.get_full_name() or target.username} به «{state}» تغییر کرد.")
    return redirect("accounts:staff_users")
