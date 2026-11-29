"""Permission-scoped CSV export for the secretariat online-request queue.

The file is UTF-8 with BOM so common desktop spreadsheet applications detect
Persian text correctly. Only metadata needed for tracking is exported; request
body HTML and private attachment details are deliberately excluded.
"""
from __future__ import annotations

import csv
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponseBadRequest, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.secretariat.models import OnlineRequest
from apps.secretariat.online_request_filtering import filter_submission_date_range
from apps.secretariat.online_request_views import _visible_requests


class _Echo :
    """Minimal writer target used by csv.writer for streaming output."""

    def write(self, value: str) -> str :
        return value


HEADERS = (
    "کد پیگیری",
    "تاریخ و ساعت ارسال",
    "نام و نام خانوادگی وکیل",
    "شماره همراه",
    "شماره پرونده/پروانه",
    "موضوع درخواست",
    "نوع درخواست",
    "وضعیت درخواست",
    "شماره ثبت دبیرخانه",
)


def _safe_spreadsheet_value(value) -> str :
    """Neutralize spreadsheet formula injection in untrusted text fields."""
    if value is None :
        return ""
    text = str(value)
    probe = text.lstrip(" \t\r\n")
    if probe.startswith(("=", "+", "-", "@")) :
        return "'" + text
    return text


def _force_spreadsheet_text(value) -> str :
    """Keep identifiers such as phone and case numbers as text in Excel."""
    text = _safe_spreadsheet_value(value)
    if text and not text.startswith("'") :
        return "'" + text
    return text


def _format_submitted_at(value) -> str :
    if value is None :
        return ""
    if isinstance(value, datetime) and timezone.is_aware(value) :
        value = timezone.localtime(value)
    return value.strftime("%Y-%m-%d %H:%M")


def _request_export_row(online_request) -> tuple[str, ...] :
    profile = online_request.member_profile
    user = profile.user
    full_name = " ".join(
        part for part in (getattr(user, "first_name", ""), getattr(user, "last_name", ""))
        if part
    ).strip()
    if not full_name :
        full_name = getattr(user, "username", "")

    registered_letter = getattr(online_request, "registered_letter", None)
    registration_number = getattr(registered_letter, "registration_number", "")
    get_status_display = getattr(online_request, "get_status_display", None)
    status_label = get_status_display() if callable(get_status_display) else online_request.status

    values = (
        _safe_spreadsheet_value(online_request.reference_code),
        _format_submitted_at(online_request.submitted_at),
        _safe_spreadsheet_value(full_name),
        _force_spreadsheet_text(getattr(user, "mobile", "")),
        _force_spreadsheet_text(getattr(profile, "license_number", "")),
        _safe_spreadsheet_value(online_request.subject),
        _safe_spreadsheet_value(online_request.get_request_type_display()),
        _safe_spreadsheet_value(status_label),
        _force_spreadsheet_text(registration_number),
    )
    return values


def _filtered_export_queryset(request) :
    queryset = _visible_requests(request.user)

    status = (request.GET.get("status") or "").strip()
    valid_statuses = {value for value, _label in OnlineRequest.Status.choices}
    if status in valid_statuses :
        queryset = queryset.filter(status = status)
    request_type = (request.GET.get("request_type") or "").strip()
    valid_request_types = {value for value, _label in OnlineRequest.RequestType.choices}
    if request_type in valid_request_types :
        queryset = queryset.filter(request_type = request_type)

    query = (request.GET.get("q") or "").strip()
    if query :
        queryset = queryset.filter(
            Q(reference_code__icontains = query)
            | Q(subject__icontains = query)
            | Q(member_profile__first_name__icontains = query)
            | Q(member_profile__last_name__icontains = query)
            | Q(member_profile__user__mobile__icontains = query)
            | Q(member_profile__license_number__icontains = query)
        )

    queryset, errors = filter_submission_date_range(
        queryset,
        (request.GET.get("date_from") or "").strip(),
        (request.GET.get("date_to") or "").strip(),
    )
    if errors :
        return None, errors

    queryset = queryset.select_related(
        "association", "member_profile__user", "registered_letter"
    ).order_by("-submitted_at", "-pk")
    return queryset, []


@login_required
@require_GET
def export_requests_csv(request) :
    """Download all rows matching the exact filters shown in the queue."""
    queryset, errors = _filtered_export_queryset(request)
    if errors :
        response = HttpResponseBadRequest("\n".join(errors), content_type = "text/plain; charset=utf-8")
        response["Cache-Control"] = "private, no-store"
        return response

    writer = csv.writer(_Echo(), lineterminator = "\r\n")

    def rows() :
        # UTF-8 BOM is recognized by Excel and similar spreadsheet programs.
        yield "\ufeff"
        yield writer.writerow(HEADERS)
        for online_request in queryset.iterator(chunk_size = 1000) :
            yield writer.writerow(_request_export_row(online_request))

    filename = f"online-requests-{timezone.localdate():%Y%m%d}.csv"
    response = StreamingHttpResponse(
        rows(),
        content_type = "text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
