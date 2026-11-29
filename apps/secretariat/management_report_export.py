"""Permission-scoped XLSX export for the management dashboard.

The workbook contains aggregated operational metrics only. Letter subjects,
bodies, senders, attachments, and individual online-request details are never
exported from this endpoint.
"""
from __future__ import annotations

from datetime import datetime, time
from io import BytesIO

import jdatetime
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import (
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

from .models import Delivery
from .online_request_models import OnlineRequest
from .reports import _get_report_date_filter, _month_start_with_offset


NAVY = "174A6E"
GOLD = "C59B45"
TEAL = "367D83"
PALE_BLUE = "F1F6FA"
PALE_GOLD = "FBF6EA"
LIGHT_BORDER = "E3EAF0"
DARK_TEXT = "203D54"
MUTED_TEXT = "718096"
WHITE = "FFFFFF"

THIN_BOTTOM = Border(bottom=Side(style="thin", color=LIGHT_BORDER))


def _safe_excel_text(value) -> str:
    """Prevent text values from being interpreted as spreadsheet formulas."""
    text = "" if value is None else str(value)
    if text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _set_rtl(worksheet) -> None:
    worksheet.sheet_view.rightToLeft = True
    worksheet.sheet_properties.pageSetUpPr.fitToPage = True
    worksheet.page_setup.fitToWidth = 1
    worksheet.page_setup.fitToHeight = 0
    worksheet.page_setup.orientation = "landscape"


def _write_title(worksheet, title: str, last_column: int) -> None:
    worksheet.merge_cells(
        start_row=1,
        start_column=1,
        end_row=1,
        end_column=last_column,
    )
    cell = worksheet.cell(row=1, column=1, value=_safe_excel_text(title))
    cell.fill = PatternFill("solid", fgColor=NAVY)
    cell.font = Font(name="Arial", size=15, bold=True, color=WHITE)
    cell.alignment = Alignment(horizontal="center", vertical="center")
    worksheet.row_dimensions[1].height = 32


def _style_header(worksheet, row_number: int, start_column: int, end_column: int) -> None:
    for column in range(start_column, end_column + 1):
        cell = worksheet.cell(row=row_number, column=column)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.font = Font(name="Arial", size=10, bold=True, color=WHITE)
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        )
        cell.border = THIN_BOTTOM
    worksheet.row_dimensions[row_number].height = 25


def _style_body(worksheet, start_row: int, end_row: int, start_column: int, end_column: int) -> None:
    for row_number in range(start_row, end_row + 1):
        for column in range(start_column, end_column + 1):
            cell = worksheet.cell(row=row_number, column=column)
            cell.font = Font(name="Arial", size=10, color=DARK_TEXT)
            cell.alignment = Alignment(
                horizontal="right" if column == start_column else "center",
                vertical="center",
                wrap_text=True,
            )
            cell.border = THIN_BOTTOM
            if row_number % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F8FAFC")
        worksheet.row_dimensions[row_number].height = 22


def _set_metadata_row(worksheet, row_number: int, label: str, value: str, merge_to: int = 4) -> None:
    label_cell = worksheet.cell(row=row_number, column=1, value=_safe_excel_text(label))
    label_cell.font = Font(name="Arial", size=10, bold=True, color=NAVY)
    label_cell.fill = PatternFill("solid", fgColor=PALE_BLUE)
    label_cell.alignment = Alignment(horizontal="right", vertical="center")

    if merge_to > 2:
        worksheet.merge_cells(
            start_row=row_number,
            start_column=2,
            end_row=row_number,
            end_column=merge_to,
        )
    value_cell = worksheet.cell(row=row_number, column=2, value=_safe_excel_text(value))
    value_cell.font = Font(name="Arial", size=10, color=DARK_TEXT)
    value_cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True)
    worksheet.row_dimensions[row_number].height = 23


def _jalali_date_label(report_date_filter) -> str:
    if not report_date_filter:
        return "تمام سوابق"

    start_date = jdatetime.date.fromgregorian(
        date=report_date_filter["start_date"]
    )
    end_date = jdatetime.date.fromgregorian(
        date=report_date_filter["end_date"]
    )
    return f"از {start_date.strftime('%Y/%m/%d')} تا {end_date.strftime('%Y/%m/%d')}"


def _get_authorized_scope(user):
    """Return exactly the organizational scope used by the dashboard."""
    if not user.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        raise PermissionDenied(
            "حساب وکیل یا کارآموز به گزارش مدیریتی کارکنان دسترسی ندارد."
        )

    if not user.groups.filter(
        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
    ).exists():
        raise PermissionDenied(
            "دسترسی به گزارش مدیریتی برای این حساب مجاز نیست."
        )

    active_memberships = StaffMembership.objects.filter(
        user=user,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
        association__is_active=True,
    )

    if not active_memberships.exists():
        raise PermissionDenied(
            "همکاری فعال با کانون برای این حساب پیدا نشد."
        )

    is_global_manager = user.groups.filter(
        name=MANAGERS_GROUP_NAME
    ).exists()
    active_association_ids = active_memberships.values_list(
        "association_id",
        flat=True,
    )

    if is_global_manager:
        units = OrganizationalUnit.objects.filter(
            association_id__in=active_association_ids,
            association__is_active=True,
            is_active=True,
        )
        scope_label = "تمام واحدهای کانون‌های دارای همکاری فعال"
    else:
        manager_unit_ids = UnitAssignment.objects.filter(
            membership__in=active_memberships,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_active=True,
            ended_at__isnull=True,
            unit__is_active=True,
            unit__association__is_active=True,
        ).values_list("unit_id", flat=True)

        if not manager_unit_ids.exists():
            raise PermissionDenied(
                "برای مشاهده گزارش، مسئولیت فعال یک واحد لازم است."
            )

        units = OrganizationalUnit.objects.filter(
            pk__in=manager_unit_ids,
            is_active=True,
            association__is_active=True,
        )
        scope_label = "واحدهای تحت مسئولیت شما"

    units = units.select_related("association").distinct().order_by(
        "association__name",
        "name",
    )

    return {
        "is_global_manager": is_global_manager,
        "active_association_ids": active_association_ids,
        "units": units,
        "unit_ids": units.values_list("pk", flat=True),
        "scope_label": scope_label,
    }


def _write_summary_sheet(
    workbook,
    *,
    date_label: str,
    scope_label: str,
    unit_count: int,
    delivery_counts: dict,
    online_request_total: int | None,
):
    worksheet = workbook.active
    worksheet.title = "خلاصه مدیریتی"
    _set_rtl(worksheet)
    _write_title(worksheet, "گزارش مدیریتی گردش ابلاغ‌ها", 4)

    _set_metadata_row(worksheet, 2, "بازه گزارش", date_label)
    _set_metadata_row(worksheet, 3, "محدوده دسترسی", scope_label)

    headers = ("شاخص", "مقدار")
    for column, header in enumerate(headers, start=1):
        worksheet.cell(row=5, column=column, value=header)
    _style_header(worksheet, 5, 1, 2)

    rows = [
        ("تعداد واحدها", unit_count),
        ("کل ابلاغ‌ها", delivery_counts["total"]),
        ("در انتظار دریافت", delivery_counts["pending"]),
        ("در حال اقدام", delivery_counts["in_progress"]),
        ("مختومه", delivery_counts["completed"]),
    ]
    if online_request_total is not None:
        rows.append(("کل درخواست‌های آنلاین", online_request_total))

    for row_number, (label, value) in enumerate(rows, start=6):
        worksheet.cell(row=row_number, column=1, value=_safe_excel_text(label))
        worksheet.cell(row=row_number, column=2, value=int(value))
    _style_body(worksheet, 6, 5 + len(rows), 1, 2)

    worksheet.column_dimensions["A"].width = 30
    worksheet.column_dimensions["B"].width = 22
    worksheet.column_dimensions["C"].width = 18
    worksheet.column_dimensions["D"].width = 18
    worksheet.freeze_panes = "A6"
    worksheet.print_title_rows = "1:5"
    return worksheet


def _write_unit_sheet(workbook, *, units, deliveries):
    worksheet = workbook.create_sheet("عملکرد واحدها")
    _set_rtl(worksheet)
    _write_title(worksheet, "گزارش عملکرد واحدهای سازمانی", 6)

    headers = (
        "واحد سازمانی",
        "کانون",
        "کل ابلاغ‌ها",
        "در انتظار دریافت",
        "در حال اقدام",
        "مختومه",
    )
    for column, header in enumerate(headers, start=1):
        worksheet.cell(row=3, column=column, value=header)
    _style_header(worksheet, 3, 1, len(headers))

    aggregate_rows = deliveries.values("recipient_unit_id").annotate(
        total=Count("pk"),
        pending=Count("pk", filter=Q(status=Delivery.Status.PENDING)),
        in_progress=Count("pk", filter=Q(status=Delivery.Status.IN_PROGRESS)),
        completed=Count("pk", filter=Q(status=Delivery.Status.COMPLETED)),
    )
    stats_by_unit = {
        row["recipient_unit_id"]: row
        for row in aggregate_rows
    }

    row_number = 4
    for unit in units:
        stats = stats_by_unit.get(unit.pk, {})
        values = (
            unit.name,
            unit.association.name,
            stats.get("total", 0),
            stats.get("pending", 0),
            stats.get("in_progress", 0),
            stats.get("completed", 0),
        )
        for column, value in enumerate(values, start=1):
            worksheet.cell(
                row=row_number,
                column=column,
                value=_safe_excel_text(value) if isinstance(value, str) else int(value),
            )
        row_number += 1

    if row_number == 4:
        worksheet.merge_cells("A4:F4")
        worksheet["A4"] = "واحد فعالی در محدوده دسترسی وجود ندارد."
        worksheet["A4"].alignment = Alignment(horizontal="center", vertical="center")
        worksheet["A4"].font = Font(name="Arial", size=10, color=MUTED_TEXT)
        row_number = 5
    else:
        _style_body(worksheet, 4, row_number - 1, 1, len(headers))

    worksheet.auto_filter.ref = f"A3:F{max(3, row_number - 1)}"
    worksheet.freeze_panes = "A4"
    for column, width in {
        "A": 28,
        "B": 28,
        "C": 16,
        "D": 19,
        "E": 17,
        "F": 14,
    }.items():
        worksheet.column_dimensions[column].width = width
    worksheet.print_title_rows = "1:3"
    return worksheet


def _write_monthly_sheet(
    workbook,
    *,
    month_starts,
    deliveries,
    online_requests,
    chart_start_at,
    chart_end_at,
    is_global_manager: bool,
):
    worksheet = workbook.create_sheet("روند ماهانه")
    _set_rtl(worksheet)
    column_count = 3 if is_global_manager else 2
    _write_title(worksheet, "روند ماهانه فعالیت‌ها", column_count)

    headers = ["ماه شمسی", "تعداد ابلاغ‌ها"]
    if is_global_manager:
        headers.append("درخواست‌های آنلاین")
    for column, header in enumerate(headers, start=1):
        worksheet.cell(row=3, column=column, value=header)
    _style_header(worksheet, 3, 1, len(headers))

    monthly_delivery_rows = (
        deliveries
        .filter(sent_at__gte=chart_start_at, sent_at__lt=chart_end_at)
        .values("sent_at__year", "sent_at__month")
        .annotate(total=Count("pk"))
    )
    delivery_counts = {
        (row["sent_at__year"], row["sent_at__month"]): row["total"]
        for row in monthly_delivery_rows
    }

    online_counts = {}
    if is_global_manager and online_requests is not None:
        monthly_online_rows = (
            online_requests
            .filter(submitted_at__gte=chart_start_at, submitted_at__lt=chart_end_at)
            .values("submitted_at__year", "submitted_at__month")
            .annotate(total=Count("pk"))
        )
        online_counts = {
            (row["submitted_at__year"], row["submitted_at__month"]): row["total"]
            for row in monthly_online_rows
        }

    for row_number, month in enumerate(month_starts, start=4):
        jalali_month = jdatetime.date.fromgregorian(date=month)
        values = [
            jalali_month.strftime("%Y/%m"),
            delivery_counts.get((month.year, month.month), 0),
        ]
        if is_global_manager:
            values.append(online_counts.get((month.year, month.month), 0))
        for column, value in enumerate(values, start=1):
            worksheet.cell(
                row=row_number,
                column=column,
                value=_safe_excel_text(value) if isinstance(value, str) else int(value),
            )

    last_row = max(3, 3 + len(month_starts))
    if month_starts:
        _style_body(worksheet, 4, last_row, 1, len(headers))
    worksheet.auto_filter.ref = f"A3:{get_column_letter(len(headers))}{last_row}"
    worksheet.freeze_panes = "A4"
    worksheet.column_dimensions["A"].width = 18
    worksheet.column_dimensions["B"].width = 20
    if is_global_manager:
        worksheet.column_dimensions["C"].width = 24
    worksheet.print_title_rows = "1:3"
    return worksheet


def _write_online_request_sheet(workbook, *, online_requests):
    worksheet = workbook.create_sheet("درخواست‌های آنلاین")
    _set_rtl(worksheet)
    _write_title(worksheet, "گزارش تجمیعی درخواست‌های آنلاین", 5)

    worksheet.merge_cells("A3:B3")
    worksheet["A3"] = "توزیع بر اساس وضعیت"
    worksheet.merge_cells("D3:E3")
    worksheet["D3"] = "توزیع بر اساس نوع درخواست"
    for cell_ref in ("A3", "D3"):
        cell = worksheet[cell_ref]
        cell.fill = PatternFill("solid", fgColor=TEAL)
        cell.font = Font(name="Arial", size=10, bold=True, color=WHITE)
        cell.alignment = Alignment(horizontal="center", vertical="center")

    headers = (("وضعیت", "تعداد"), ("نوع درخواست", "تعداد"))
    for start_column, pair in ((1, headers[0]), (4, headers[1])):
        for offset, header in enumerate(pair):
            worksheet.cell(row=4, column=start_column + offset, value=header)
    _style_header(worksheet, 4, 1, 2)
    _style_header(worksheet, 4, 4, 5)

    status_counts = dict(
        online_requests
        .values("status")
        .annotate(total=Count("pk"))
        .values_list("status", "total")
    )
    type_counts = dict(
        online_requests
        .values("request_type")
        .annotate(total=Count("pk"))
        .values_list("request_type", "total")
    )

    max_rows = max(len(OnlineRequest.Status.choices), len(OnlineRequest.RequestType.choices))
    for offset in range(max_rows):
        row_number = 5 + offset
        if offset < len(OnlineRequest.Status.choices):
            value, label = OnlineRequest.Status.choices[offset]
            worksheet.cell(row=row_number, column=1, value=_safe_excel_text(label))
            worksheet.cell(row=row_number, column=2, value=status_counts.get(value, 0))
        if offset < len(OnlineRequest.RequestType.choices):
            value, label = OnlineRequest.RequestType.choices[offset]
            worksheet.cell(row=row_number, column=4, value=_safe_excel_text(label))
            worksheet.cell(row=row_number, column=5, value=type_counts.get(value, 0))

    _style_body(worksheet, 5, 4 + max_rows, 1, 2)
    _style_body(worksheet, 5, 4 + max_rows, 4, 5)
    worksheet.column_dimensions["A"].width = 29
    worksheet.column_dimensions["B"].width = 14
    worksheet.column_dimensions["C"].width = 4
    worksheet.column_dimensions["D"].width = 34
    worksheet.column_dimensions["E"].width = 14
    worksheet.freeze_panes = "A5"
    worksheet.print_title_rows = "1:4"
    return worksheet


@login_required
@require_GET
def management_dashboard_export(request):
    """Export the management dashboard's aggregated, permission-scoped metrics."""
    scope = _get_authorized_scope(request.user)
    is_global_manager = scope["is_global_manager"]
    units = scope["units"]

    try:
        report_date_filter = _get_report_date_filter(request)
    except ValidationError as exc:
        response = HttpResponseBadRequest(
            "\n".join(exc.messages),
            content_type="text/plain; charset=utf-8",
        )
        response["Cache-Control"] = "private, no-store"
        return response

    deliveries = Delivery.objects.filter(
        recipient_unit_id__in=scope["unit_ids"],
    )
    if report_date_filter:
        deliveries = deliveries.filter(
            sent_at__gte=report_date_filter["start_at"],
            sent_at__lt=report_date_filter["end_at"],
        )

    delivery_counts = {
        "total": deliveries.count(),
        "pending": deliveries.filter(status=Delivery.Status.PENDING).count(),
        "in_progress": deliveries.filter(status=Delivery.Status.IN_PROGRESS).count(),
        "completed": deliveries.filter(status=Delivery.Status.COMPLETED).count(),
    }

    online_requests = None
    online_request_total = None
    if is_global_manager:
        online_requests = OnlineRequest.objects.filter(
            association_id__in=scope["active_association_ids"],
        )
        if report_date_filter:
            online_requests = online_requests.filter(
                submitted_at__gte=report_date_filter["start_at"],
                submitted_at__lt=report_date_filter["end_at"],
            )
        online_request_total = online_requests.count()

    today = timezone.localdate()
    current_month = today.replace(day=1)

    if report_date_filter:
        first_month = report_date_filter["start_date"].replace(day=1)
        last_month = report_date_filter["end_date"].replace(day=1)
        month_count = (
            (last_month.year - first_month.year) * 12
            + last_month.month - first_month.month
            + 1
        )
        month_starts = [
            _month_start_with_offset(first_month, offset)
            for offset in range(month_count)
        ]
        chart_start_at = report_date_filter["start_at"]
        chart_end_at = report_date_filter["end_at"]
    else:
        month_starts = [
            _month_start_with_offset(current_month, offset)
            for offset in range(-5, 1)
        ]
        next_month = _month_start_with_offset(current_month, 1)
        current_tz = timezone.get_current_timezone()
        chart_start_at = timezone.make_aware(
            datetime.combine(month_starts[0], time.min),
            current_tz,
        )
        chart_end_at = timezone.make_aware(
            datetime.combine(next_month, time.min),
            current_tz,
        )

    workbook = Workbook()
    workbook.properties.title = "گزارش مدیریتی گردش ابلاغ‌ها"
    workbook.properties.subject = "گزارش تجمیعی و محدوده‌دار مدیریتی"
    workbook.properties.creator = "سامانه ابلاغ کانون"

    _write_summary_sheet(
        workbook,
        date_label=_jalali_date_label(report_date_filter),
        scope_label=scope["scope_label"],
        unit_count=units.count(),
        delivery_counts=delivery_counts,
        online_request_total=online_request_total,
    )
    _write_unit_sheet(
        workbook,
        units=units,
        deliveries=deliveries,
    )
    _write_monthly_sheet(
        workbook,
        month_starts=month_starts,
        deliveries=Delivery.objects.filter(
            recipient_unit_id__in=scope["unit_ids"],
        ),
        online_requests=(
            OnlineRequest.objects.filter(
                association_id__in=scope["active_association_ids"],
            ) if is_global_manager else None
        ),
        chart_start_at=chart_start_at,
        chart_end_at=chart_end_at,
        is_global_manager=is_global_manager,
    )

    if is_global_manager:
        _write_online_request_sheet(
            workbook,
            online_requests=online_requests,
        )

    output = BytesIO()
    workbook.save(output)
    output.seek(0)

    filename = f"management-report-{timezone.localdate():%Y%m%d}.xlsx"
    response = HttpResponse(
        output.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
