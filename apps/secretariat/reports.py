
import re
from datetime import date, datetime, time, timedelta

import jdatetime

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import (
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

from .models import Delivery
from .online_request_models import OnlineRequest
from django.core.paginator import Paginator


def _month_start_with_offset(month_start, offset):
    index = month_start.year * 12 + month_start.month - 1 + offset
    year, month_index = divmod(index, 12)
    return date(year, month_index + 1, 1)


PERSIAN_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _parse_jalali_date(value, field_label):
    value = (
        (value or "")
        .strip()
        .translate(PERSIAN_DIGITS)
        .replace("-", "/")
    )

    # Datepicker may submit the date together with the current time.
    # The report filter uses complete calendar days, so only the date matters.
    date_value = value.split(maxsplit=1)[0] if value else ""

    if not re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", date_value):
        raise ValidationError(f"فرمت {field_label} معتبر نیست.")

    try:
        year, month, day = map(int, date_value.split("/"))
        return jdatetime.date(year, month, day).togregorian()
    except ValueError as exc:
        raise ValidationError(f"تاریخ {field_label} معتبر نیست.") from exc


def _get_report_date_filter(request):
    start_raw = request.GET.get("start_date", "").strip()
    end_raw = request.GET.get("end_date", "").strip()

    if not start_raw and not end_raw:
        return None

    if not start_raw or not end_raw:
        raise ValidationError("تاریخ شروع و پایان را هر دو وارد کنید.")

    start_date = _parse_jalali_date(start_raw, "شروع")
    end_date = _parse_jalali_date(end_raw, "پایان")

    if start_date > end_date:
        raise ValidationError("تاریخ شروع نباید بعد از تاریخ پایان باشد.")

    month_distance = (
        (end_date.year - start_date.year) * 12
        + end_date.month - start_date.month
    )

    if month_distance > 60:
        raise ValidationError("بازه گزارش نمی‌تواند بیشتر از پنج سال باشد.")

    current_tz = timezone.get_current_timezone()

    start_at = timezone.make_aware(
        datetime.combine(start_date, time.min),
        current_tz,
    )

    end_at = timezone.make_aware(
        datetime.combine(end_date + timedelta(days=1), time.min),
        current_tz,
    )

    return {
        "start_date": start_date,
        "end_date": end_date,
        "start_at": start_at,
        "end_at": end_at,
        "start_value": start_raw,
        "end_value": end_raw,
    }


@login_required
def management_dashboard(request):
    """Show operational delivery metrics within the user's management scope.

    Global Managers see active units only in associations where they have an
    active staff membership. Unit managers see only units to which they have
    an active UNIT_MANAGER assignment. No letter subject, body, sender or
    attachment data is included in this report.
    """
    user = request.user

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

    # Determine the organizational units visible to the current user.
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

    units = units.select_related("association").order_by(
        "association__name",
        "name",
    )

    unit_ids = units.values_list("pk", flat=True)

    # Date filtering
    date_error = ""

    try:
        report_date_filter = _get_report_date_filter(request)
    except ValidationError as exc:
        report_date_filter = None
        date_error = " ".join(exc.messages)

    # Deliveries visible within the user's authorized scope.
    base_scoped_deliveries = Delivery.objects.filter(
        recipient_unit_id__in=unit_ids,
    )

    scoped_deliveries = base_scoped_deliveries

    unit_date_filter = Q()

    if report_date_filter:
        start_at = report_date_filter["start_at"]
        end_at = report_date_filter["end_at"]

        scoped_deliveries = scoped_deliveries.filter(
            sent_at__gte=start_at,
            sent_at__lt=end_at,
        )

        unit_date_filter &= Q(
            received_deliveries__sent_at__gte=start_at,
            received_deliveries__sent_at__lt=end_at,
        )

    # Unit-level delivery statistics.
    unit_rows = units.annotate(
        total_count=Count(
            "received_deliveries",
            filter=unit_date_filter,
            distinct=True,
        ),
        pending_count=Count(
            "received_deliveries",
            filter=unit_date_filter & Q(
                received_deliveries__status=Delivery.Status.PENDING
            ),
            distinct=True,
        ),
        in_progress_count=Count(
            "received_deliveries",
            filter=unit_date_filter & Q(
                received_deliveries__status=Delivery.Status.IN_PROGRESS
            ),
            distinct=True,
        ),
        completed_count=Count(
            "received_deliveries",
            filter=unit_date_filter & Q(
                received_deliveries__status=Delivery.Status.COMPLETED
            ),
            distinct=True,
        ),
    )

    # Delivery status distribution within the user's authorized scope.
    delivery_status_counts = dict(
        scoped_deliveries
        .values("status")
        .annotate(total=Count("pk"))
        .values_list("status", "total")
    )

    delivery_status_chart = {
        "labels": [
            label
            for value, label in Delivery.Status.choices
        ],
        "values": [
            delivery_status_counts.get(value, 0)
            for value, label in Delivery.Status.choices
        ],
    }

    # Unit performance chart.
    unit_chart_rows = list(
        unit_rows.values(
            "name",
            "association__name",
            "total_count",
            "completed_count",
        )
    )

    unit_performance_chart = {
        "labels": [
            f'{row["association__name"]} - {row["name"]}'
            for row in unit_chart_rows
        ],
        "total": [
            row["total_count"]
            for row in unit_chart_rows
        ],
        "completed": [
            row["completed_count"]
            for row in unit_chart_rows
        ],
    }

    # Monthly delivery activity.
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

        chart_deliveries = scoped_deliveries

    else:
        month_starts = [
            _month_start_with_offset(current_month, offset)
            for offset in range(-5, 1)
        ]

        next_month = _month_start_with_offset(current_month, 1)

        chart_start_at = timezone.make_aware(
            datetime.combine(month_starts[0], time.min),
            timezone.get_current_timezone(),
        )

        chart_end_at = timezone.make_aware(
            datetime.combine(next_month, time.min),
            timezone.get_current_timezone(),
        )

        chart_deliveries = base_scoped_deliveries.filter(
            sent_at__gte=chart_start_at,
            sent_at__lt=chart_end_at,
        )

    delivery_month_rows = (
        chart_deliveries
        .values("sent_at__year", "sent_at__month")
        .annotate(total=Count("pk"))
    )

    delivery_month_counts = {
        (row["sent_at__year"], row["sent_at__month"]): row["total"]
        for row in delivery_month_rows
    }

    # Online request reports are available only to global managers.
    online_request_total = None
    online_request_status_chart = None
    online_request_type_chart = None
    online_request_month_counts = {}

    if is_global_manager:
        online_requests = OnlineRequest.objects.filter(
            association_id__in=active_association_ids
        )

        # Apply the selected date range without rebuilding the queryset.
        if report_date_filter:
            online_requests = online_requests.filter(
                submitted_at__gte=report_date_filter["start_at"],
                submitted_at__lt=report_date_filter["end_at"],
            )

        online_request_total = online_requests.count()

        request_status_counts = dict(
            online_requests
            .values("status")
            .annotate(total=Count("pk"))
            .values_list("status", "total")
        )

        online_request_status_chart = {
            "labels": [
                label
                for value, label in OnlineRequest.Status.choices
            ],
            "values": [
                request_status_counts.get(value, 0)
                for value, label in OnlineRequest.Status.choices
            ],
        }

        request_type_counts = dict(
            online_requests
            .values("request_type")
            .annotate(total=Count("pk"))
            .values_list("request_type", "total")
        )

        online_request_type_chart = {
            "labels": [
                label
                for value, label in OnlineRequest.RequestType.choices
            ],
            "values": [
                request_type_counts.get(value, 0)
                for value, label in OnlineRequest.RequestType.choices
            ],
        }

        chart_online_requests = online_requests

        if not report_date_filter:
            chart_online_requests = chart_online_requests.filter(
                submitted_at__gte=chart_start_at,
                submitted_at__lt=chart_end_at,
            )

        request_month_rows = (
            chart_online_requests
            .values("submitted_at__year", "submitted_at__month")
            .annotate(total=Count("pk"))
        )

        online_request_month_counts = {
            (
                row["submitted_at__year"],
                row["submitted_at__month"],
            ): row["total"]
            for row in request_month_rows
        }

    # Combined monthly activity chart.
    monthly_activity_chart = {
        "labels": [
            (
                lambda jalali: f"{jalali.year}/{jalali.month:02d}"
            )(jdatetime.date.fromgregorian(date=month))
            for month in month_starts
        ],
        "deliveries": [
            delivery_month_counts.get((month.year, month.month), 0)
            for month in month_starts
        ],
        "online_requests": [
            online_request_month_counts.get((month.year, month.month), 0)
            for month in month_starts
        ] if is_global_manager else [],
    }

    page_obj = Paginator(unit_rows, 25).get_page(request.GET.get("page"))

    context = {
        "scope_label": scope_label,
        "is_global_manager": is_global_manager,
        "unit_rows": page_obj.object_list,
        "page_obj": page_obj,
        "unit_count": units.count(),
        # Reuse the grouped status aggregation above; avoid four extra COUNT queries.
        "total_count": sum(delivery_status_counts.values()),
        "pending_count": delivery_status_counts.get(Delivery.Status.PENDING, 0),
        "in_progress_count": delivery_status_counts.get(Delivery.Status.IN_PROGRESS, 0),
        "completed_count": delivery_status_counts.get(Delivery.Status.COMPLETED, 0),
        "delivery_status_chart": delivery_status_chart,
        "unit_performance_chart": unit_performance_chart,
        "monthly_activity_chart": monthly_activity_chart,
        "online_request_total": online_request_total,
        "online_request_status_chart": online_request_status_chart,
        "online_request_type_chart": online_request_type_chart,
        "start_date_value": request.GET.get("start_date", ""),
        "end_date_value": request.GET.get("end_date", ""),
        "date_error": date_error,
    }

    return render(
        request,
        "secretariat/management_dashboard.html",
        context,
    )
