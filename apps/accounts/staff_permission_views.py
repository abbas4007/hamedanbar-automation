"""Superuser-only editor for Django's native Group/Permission assignments.

The screen intentionally exposes permissions belonging to project apps only.
It never exposes Django auth/admin permissions or the shared User model perms.
"""

from __future__ import annotations

import logging
from collections import OrderedDict

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .managers import (
    MEMBERS_GROUP_NAME,
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)


logger = logging.getLogger(__name__)


CORE_GROUP_NAMES = (
    MEMBERS_GROUP_NAME,
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)


SYSTEM_APP_LABELS = {
    "admin",
    "auth",
    "contenttypes",
    "sessions",
    "messages",
    "staticfiles",
    "sites",
    "accounts",
}


GROUP_LABELS = {
    MEMBERS_GROUP_NAME: "اعضای کانون",
    EMPLOYEES_GROUP_NAME: "کارکنان",
    MANAGERS_GROUP_NAME: "مدیران",
}


def _require_superuser(request):
    if (
        not request.user.is_authenticated
        or not request.user.is_active
        or not request.user.is_superuser
    ):
        raise PermissionDenied(
            "مدیریت مجوزها فقط در اختیار ابرمدیر سامانه است."
        )


def _project_app_labels():
    """Return local project app labels, excluding framework and accounts apps.

    Optional settings.STAFF_PERMISSION_APP_LABELS can narrow the list.
    It can never expand the list to Django/framework apps or accounts.
    """

    local_labels = {
        config.label
        for config in apps.get_app_configs()
        if (
            config.name.startswith("apps.")
            and config.label not in SYSTEM_APP_LABELS
        )
    }

    configured = getattr(
        settings,
        "STAFF_PERMISSION_APP_LABELS",
        None,
    )

    if configured is not None:
        requested = {
            str(label).strip()
            for label in configured
            if str(label).strip()
        }

        return local_labels.intersection(requested)

    return local_labels


def _assignable_permissions(search=""):
    app_labels = _project_app_labels()

    queryset = (
        Permission.objects
        .select_related("content_type")
        .filter(content_type__app_label__in=app_labels)
    )

    if search:
        queryset = queryset.filter(
            Q(name__icontains=search)
            | Q(codename__icontains=search)
            | Q(content_type__model__icontains=search)
            | Q(content_type__app_label__icontains=search)
        )

    return queryset.order_by(
        "content_type__app_label",
        "content_type__model",
        "codename",
    )


def _build_permission_sections(permissions, selected_ids):
    sections = OrderedDict()

    for permission in permissions:
        model_class = permission.content_type.model_class()

        if model_class is None:
            # Ignore stale ContentType rows left by removed models.
            continue

        app_label = permission.content_type.app_label

        try:
            app_config = apps.get_app_config(app_label)
            app_title = str(app_config.verbose_name)
        except LookupError:
            app_title = app_label

        model_title = str(model_class._meta.verbose_name_plural)
        key = (app_label, permission.content_type.model)

        if key not in sections:
            sections[key] = {
                "app_label": app_label,
                "app_title": app_title,
                "model_title": model_title,
                "permissions": [],
            }

        sections[key]["permissions"].append({
            "id": permission.pk,
            "name": permission.name,
            "codename": permission.codename,
            "selected": permission.pk in selected_ids,
        })

    return list(sections.values())


@login_required
@require_http_methods(["GET", "POST"])
def staff_permission_matrix(request):
    """Inspect/update native Django permissions assigned to core role groups.

    Only active superusers can use this endpoint. It changes Group.permissions
    only; it does not alter user membership, model definitions, or User flags.
    """

    _require_superuser(request)

    groups = list(
        Group.objects
        .filter(name__in=CORE_GROUP_NAMES)
        .order_by("name")
    )

    requested_group_name = (
        request.POST.get("group")
        if request.method == "POST"
        else request.GET.get("group")
    )

    group = next(
        (
            item
            for item in groups
            if item.name == requested_group_name
        ),
        None,
    )

    if group is None:
        group = next(
            (
                item
                for item in groups
                if item.name == MANAGERS_GROUP_NAME
            ),
            None,
        )

    if group is None and groups:
        group = groups[0]

    if request.method == "POST":
        if group is None:
            messages.error(
                request,
                "هیچ‌یک از گروه‌های اصلی پیدا نشدند؛ "
                "ابتدا setup_account_groups را اجرا کن.",
            )
            return redirect("accounts:staff_permissions")

        search = (request.POST.get("q") or "").strip()
        raw_ids = request.POST.getlist("permissions")

        try:
            selected_ids = {
                int(value)
                for value in raw_ids
            }
        except (TypeError, ValueError):
            messages.error(
                request,
                "فهرست مجوزهای ارسالی معتبر نیست.",
            )
            return redirect(
                f"{reverse('accounts:staff_permissions')}?group={group.name}"
            )

        # Update only permissions visible in the current filter.
        assignable = _assignable_permissions(search)

        selected_permissions = assignable.filter(
            pk__in=selected_ids
        )

        if selected_permissions.count() != len(selected_ids):
            messages.error(
                request,
                "درخواست شامل مجوز نامعتبر یا محافظت‌شده است؛ "
                "هیچ تغییری اعمال نشد.",
            )
            return redirect(
                f"{reverse('accounts:staff_permissions')}?group={group.name}"
            )

        currently_assigned_ids = set(
            group.permissions
            .filter(pk__in=assignable.values("pk"))
            .values_list("pk", flat=True)
        )

        to_add = selected_ids - currently_assigned_ids
        to_remove = currently_assigned_ids - selected_ids

        with transaction.atomic():
            if to_add:
                group.permissions.add(
                    *assignable.filter(pk__in=to_add)
                )

            if to_remove:
                group.permissions.remove(
                    *assignable.filter(pk__in=to_remove)
                )

        logger.info(
            "Group permissions updated actor_id=%s group=%s added=%s removed=%s",
            request.user.pk,
            group.name,
            len(to_add),
            len(to_remove),
        )

        messages.success(
            request,
            f"مجوزهای گروه «{GROUP_LABELS.get(group.name, group.name)}» ذخیره شد.",
        )

        return redirect(
            f"{reverse('accounts:staff_permissions')}?group={group.name}"
        )

    search = (request.GET.get("q") or "").strip()
    permissions = list(_assignable_permissions(search))

    selected_ids = (
        set(group.permissions.values_list("pk", flat=True))
        if group
        else set()
    )

    sections = _build_permission_sections(
        permissions,
        selected_ids,
    )

    return render(
        request,
        "accounts/staff_permission_matrix.html",
        {
            "groups": groups,
            "selected_group": group,
            "group_labels": GROUP_LABELS,
            "members_group_name": MEMBERS_GROUP_NAME,
            "employees_group_name": EMPLOYEES_GROUP_NAME,
            "managers_group_name": MANAGERS_GROUP_NAME,
            "selected_group_label": (
                GROUP_LABELS.get(group.name, group.name)
                if group
                else ""
            ),
            "sections": sections,
            "search": search,
            "permission_count": len(permissions),
            "selected_count": sum(
                1
                for section in sections
                for permission in section["permissions"]
                if permission["selected"]
            ),
            "has_project_apps": bool(_project_app_labels()),
        },
    )