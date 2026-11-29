from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import AuditEvent
from .services import _json_safe
from .jalali_dates import parse_audit_date

AUDIT_PERMISSION = "auditlog.view_auditlog_sensitive"
PAGE_SIZE = 50

_ACTION_LABELS = {
    "security.login_succeeded": "ورود موفق",
    "security.login_failed": "تلاش ناموفق برای ورود",
    "security.logout": "خروج از سامانه",
    "model.created": "ایجاد اطلاعات",
    "model.updated": "ویرایش اطلاعات",
    "model.deleted": "حذف اطلاعات",
    "admin.object_added": "ایجاد رکورد در پنل مدیریت",
    "admin.object_changed": "ویرایش رکورد در پنل مدیریت",
    "admin.object_deleted": "حذف رکورد در پنل مدیریت",
    "http.mutation_request": "درخواست تغییردهنده",
    "http.forbidden_response": "درخواست غیرمجاز",
    "http.server_error": "خطای سرور",
    "http.unhandled_exception": "خطای کنترل‌نشده",
    "data.sensitive_read": "مشاهده داده یا فایل حساس",
    "profile_photo.uploaded": "بارگذاری عکس پروفایل",
    "profile_photo.replaced": "جایگزینی عکس پروفایل",
    "profile_photo.removed": "حذف عکس پروفایل",
    "permissions.user_groups_added": "افزودن کاربر به گروه",
    "permissions.user_groups_removed": "حذف کاربر از گروه",
    "permissions.user_permissions_added": "افزودن مجوز کاربر",
    "permissions.user_permissions_removed": "حذف مجوز کاربر",
    "permissions.group_permissions_added": "افزودن مجوز به گروه",
    "permissions.group_permissions_removed": "حذف مجوز از گروه",
}

_CATEGORY_LABELS = {
    "authentication": "احراز هویت",
    "authorization": "مجوزها و دسترسی‌ها",
    "security": "امنیت",
    "data_access": "دسترسی به داده",
    "http_activity": "فعالیت درخواست‌ها",
    "model_change": "تغییر اطلاعات",
    "admin_activity": "فعالیت پنل مدیریت",
    "member_profile": "پرونده اعضا",
    "workflow_history": "تاریخچه گردش کار",
    "bulk_operation": "عملیات گروهی",
    "system_error": "خطاهای سامانه",
}


def _field_label(event, field_name: str) -> str:
    """Resolve a model field's localized verbose_name without exposing its value."""
    try:
        model = apps.get_model(event.target_app, event.target_model)
        field = model._meta.get_field(field_name)
        return str(field.verbose_name)
    except Exception:
        return str(field_name)


def _attach_event_presentation(event) -> None:
    actor = getattr(event, "actor", None)
    display_name = ""
    if actor is not None:
        try:
            display_name = actor.get_full_name().strip()
        except Exception:
            display_name = ""
    event.audit_actor_name = display_name or event.actor_username_snapshot or "system"
    event.audit_action_label = _ACTION_LABELS.get(event.action, event.action)
    event.audit_category_label = _CATEGORY_LABELS.get(event.category, event.category or "—")
    event.audit_field_labels = [
        _field_label(event, name)
        for name in (event.changed_fields or [])
        if name and name != "admin_action"
    ]


def _assert_audit_permission(request: HttpRequest) -> None:
    user = request.user
    if not user.is_active or not (user.is_superuser or user.has_perm(AUDIT_PERMISSION)):
        raise PermissionDenied("شما مجوز مشاهده دفتر وقایع سامانه را ندارید.")


def _local_day_start(day):
    naive = datetime.combine(day, time.min)
    return timezone.make_aware(naive, timezone.get_current_timezone())


def _pretty_json(value) -> str:
    safe_value = _json_safe(value or {})
    return json.dumps(safe_value, ensure_ascii=False, indent=2, default=str)


@login_required
@never_cache
@require_GET
def audit_event_list(request: HttpRequest) -> HttpResponse:
    _assert_audit_permission(request)

    queryset = AuditEvent.objects.select_related("actor").all()
    filters = {
        "q": request.GET.get("q", "").strip()[:100],
        "actor": request.GET.get("actor", "").strip()[:100],
        "action": request.GET.get("action", "").strip()[:100],
        "category": request.GET.get("category", "").strip()[:40],
        "result": request.GET.get("result", "").strip()[:12],
        "ip": request.GET.get("ip", "").strip()[:45],
        "date_from": request.GET.get("date_from", "").strip()[:10],
        "date_to": request.GET.get("date_to", "").strip()[:10],
    }

    if filters["q"]:
        term = filters["q"]
        queryset = queryset.filter(
            Q(actor_username_snapshot__icontains=term)
            | Q(actor_id_snapshot__icontains=term)
            | Q(action__icontains=term)
            | Q(category__icontains=term)
            | Q(summary__icontains=term)
            | Q(target_app__icontains=term)
            | Q(target_model__icontains=term)
            | Q(target_object_id__icontains=term)
            | Q(target_label__icontains=term)
            | Q(route_name__icontains=term)
            | Q(request_path__icontains=term)
            | Q(ip_address__icontains=term)
        )
    if filters["actor"]:
        queryset = queryset.filter(
            Q(actor_username_snapshot__icontains=filters["actor"])
            | Q(actor_id_snapshot__icontains=filters["actor"])
        )
    if filters["action"]:
        queryset = queryset.filter(action=filters["action"])
    if filters["category"]:
        queryset = queryset.filter(category=filters["category"])
    if filters["result"] in {choice[0] for choice in AuditEvent.Result.choices}:
        queryset = queryset.filter(result=filters["result"])
    if filters["ip"]:
        queryset = queryset.filter(ip_address__icontains=filters["ip"])

    parsed_from = parse_audit_date(filters["date_from"])
    parsed_to = parse_audit_date(filters["date_to"])
    if parsed_from:
        queryset = queryset.filter(created_at__gte=_local_day_start(parsed_from))
    if parsed_to:
        queryset = queryset.filter(
            created_at__lt=_local_day_start(parsed_to + timedelta(days=1))
        )

    queryset = queryset.order_by("-created_at", "-pk")
    summary = queryset.aggregate(
        total=Count("pk"),
        failures=Count("pk", filter=Q(result=AuditEvent.Result.FAILURE)),
        today=Count("pk", filter=Q(created_at__date=timezone.localdate())),
    )

    paginator = Paginator(queryset, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    query_data = request.GET.copy()
    query_data.pop("page", None)

    actions = list(
        AuditEvent.objects.exclude(action="")
        .values_list("action", flat=True).distinct().order_by("action")[:150]
    )
    categories = list(
        AuditEvent.objects.exclude(category="")
        .values_list("category", flat=True).distinct().order_by("category")[:80]
    )
    action_options = [
        {"value": value, "label": _ACTION_LABELS.get(value, value)}
        for value in actions
    ]
    category_options = [
        {"value": value, "label": _CATEGORY_LABELS.get(value, value)}
        for value in categories
    ]
    for event in page_obj.object_list:
        _attach_event_presentation(event)

    return render(request, "auditlog/event_list.html", {
        "page_obj": page_obj,
        "filters": filters,
        "actions": actions,
        "categories": categories,
        "action_options": action_options,
        "category_options": category_options,
        "result_choices": AuditEvent.Result.choices,
        "summary": summary,
        "query_params": query_data.urlencode(),
        "total_count": paginator.count,
    })


@login_required
@never_cache
@require_GET
def audit_event_detail(request: HttpRequest, event_id) -> HttpResponse:
    _assert_audit_permission(request)
    event = get_object_or_404(
        AuditEvent.objects.select_related("actor"),
        event_id=event_id,
    )
    _attach_event_presentation(event)
    changed_field_items = [
        {"name": name, "label": _field_label(event, name)}
        for name in (event.changed_fields or [])
        if name and name != "admin_action"
    ]
    event.audit_category_label = _CATEGORY_LABELS.get(event.category, event.category or "—")
    return render(request, "auditlog/event_detail.html", {
        "event": event,
        "changes_json": _pretty_json(event.changes),
        "metadata_json": _pretty_json(event.metadata),
        "changed_fields": _json_safe(event.changed_fields or []),
        "changed_field_items": changed_field_items,
    })
