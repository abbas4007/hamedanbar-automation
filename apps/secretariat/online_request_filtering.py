"""Date filtering helpers for the secretariat's online-request queue."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.utils import timezone


_DATE_PATTERN = re.compile(
    r"^(?P<year>\d{4})(?P<separator>[/.-])(?P<month>\d{1,2})"
    r"(?P=separator)(?P<day>\d{1,2})$"
)
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def parse_request_filter_date(value: str | None) -> date | None:
    """Parse a Jalali date or an ISO Gregorian date without calendar guessing.

    Accepted Jalali examples: ۱۴۰۵/۰۸/۲۵, 1405.08.25, 1405-08-25.
    Gregorian compatibility is limited to ISO YYYY-MM-DD.
    """
    if value is None or not str(value).strip():
        return None

    normalized = (
        str(value)
        .translate(_DIGIT_TRANSLATION)
        .replace("\u200e", "")
        .replace("\u200f", "")
        .replace("\u202a", "")
        .replace("\u202c", "")
        .replace("\u00a0", " ")
        .strip()
    )
    match = _DATE_PATTERN.fullmatch(normalized)
    if not match:
        raise ValueError("فرمت تاریخ معتبر نیست.")

    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    separator = match.group("separator")

    # Only an ISO-formatted year in the Gregorian range is treated as Gregorian.
    if separator == "-" and 1600 <= year <= 2500:
        try:
            return date(year, month, day)
        except ValueError as exc:
            raise ValueError("تاریخ میلادی واردشده معتبر نیست.") from exc

    if not 1300 <= year <= 1500:
        raise ValueError("سال شمسی باید بین ۱۳۰۰ تا ۱۵۰۰ باشد؛ تاریخ میلادی را با قالب YYYY-MM-DD وارد کن.")

    try:
        import jdatetime

        return jdatetime.date(year, month, day).togregorian()
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("تاریخ شمسی واردشده معتبر نیست.") from exc


def _local_day_start(value: date) -> datetime:
    """Build the start of a date in Django's active timezone."""
    result = datetime.combine(value, time.min)
    if settings.USE_TZ:
        return timezone.make_aware(result, timezone.get_current_timezone())
    return result


def filter_submission_date_range(queryset, date_from: str | None, date_to: str | None):
    """Apply inclusive submitted_at date bounds and return validation messages."""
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
        queryset = queryset.filter(submitted_at__gte=_local_day_start(start_date))

    if end_date:
        exclusive_end = end_date + timedelta(days=1)
        queryset = queryset.filter(submitted_at__lt=_local_day_start(exclusive_end))

    return queryset, errors
