"""Jalali/Gregorian date-range filtering for staff delivery inboxes."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.utils import timezone

from .online_request_filtering import parse_request_filter_date


def _local_day_start(value: date) -> datetime:
    """Return local midnight for a date, respecting the project's timezone settings."""
    result = datetime.combine(value, time.min)
    if settings.USE_TZ:
        return timezone.make_aware(result, timezone.get_current_timezone())
    return result


def filter_delivery_sent_date_range(queryset, date_from: str | None, date_to: str | None):
    """Filter Delivery.sent_at inclusively by Jalali or ISO Gregorian calendar dates."""
    errors: list[str] = []

    try:
        start_date = parse_request_filter_date(date_from)
    except ValueError:
        start_date = None
        errors.append("تاریخ شروع معتبر نیست؛ نمونه صحیح: ۱۴۰۵/۰۸/۲۵")

    try:
        end_date = parse_request_filter_date(date_to)
    except ValueError:
        end_date = None
        errors.append("تاریخ پایان معتبر نیست؛ نمونه صحیح: ۱۴۰۵/۰۸/۲۵")

    if start_date and end_date and start_date > end_date:
        errors.append("تاریخ شروع نمی‌تواند بعد از تاریخ پایان باشد؛ بازه تاریخ اعمال نشد.")
        start_date = None
        end_date = None

    if start_date:
        queryset = queryset.filter(sent_at__gte=_local_day_start(start_date))

    if end_date:
        queryset = queryset.filter(
            sent_at__lt=_local_day_start(end_date + timedelta(days=1))
        )

    return queryset, errors
