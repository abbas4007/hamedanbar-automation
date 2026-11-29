from __future__ import annotations

import re
from datetime import date, datetime


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_WESTERN_TO_PERSIAN = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def normalize_digits(value: str) -> str:
    return str(value or "").translate(_PERSIAN_DIGITS).strip()


def persian_digits(value: str) -> str:
    return str(value).translate(_WESTERN_TO_PERSIAN)


def gregorian_to_jalali(value: date) -> tuple[int, int, int]:
    """Convert a Gregorian date to the Solar Hijri calendar (no third-party package)."""
    gy, gm, gd = value.year, value.month, value.day
    g_days = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        365 * gy
        + (gy2 + 3) // 4
        - (gy2 + 99) // 100
        + (gy2 + 399) // 400
        - 80
        + gd
        + g_days[gm - 1]
    )
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def jalali_to_gregorian(year: int, month: int, day: int) -> date:
    """Convert a Solar Hijri date to Gregorian and reject invalid Jalali dates."""
    if month < 1 or month > 12 or day < 1 or day > 31:
        raise ValueError("Invalid Jalali date")

    jy = year + 1595
    days = -355668 + (365 * jy) + ((jy // 33) * 8) + (((jy % 33) + 3) // 4) + day
    if month < 7:
        days += (month - 1) * 31
    else:
        days += ((month - 7) * 30) + 186

    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        gy += 100 * ((days - 1) // 36524)
        days = (days - 1) % 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1

    leap = (gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)
    month_days = (0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    gm = 1
    while gm <= 12 and gd > month_days[gm]:
        gd -= month_days[gm]
        gm += 1
    if gm > 12:
        raise ValueError("Invalid Jalali date")

    result = date(gy, gm, gd)
    if gregorian_to_jalali(result) != (year, month, day):
        raise ValueError("Invalid Jalali date")
    return result


def parse_audit_date(value: str | None) -> date | None:
    """Parse YYYY/MM/DD or YYYY-MM-DD as Jalali, while accepting Gregorian ISO dates."""
    raw = normalize_digits(value or "")
    if not raw:
        return None
    match = re.fullmatch(r"\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s*", raw)
    if not match:
        return None
    year, month, day = map(int, match.groups())
    try:
        if 1300 <= year <= 1499:
            return jalali_to_gregorian(year, month, day)
        if 1900 <= year <= 2200:
            return date(year, month, day)
    except ValueError:
        return None
    return None


def _localize_datetime(value):
    if isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None:
        # Django is imported lazily so the calendar conversion helpers are also
        # usable in isolated tests and small maintenance scripts.
        from django.utils import timezone
        return timezone.localtime(value)
    return value


def format_jalali_date(value) -> str:
    if value in (None, ""):
        return "—"
    value = _localize_datetime(value)
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        return str(value)
    year, month, day = gregorian_to_jalali(value)
    return persian_digits(f"{year:04d}/{month:02d}/{day:02d}")


def format_jalali_time(value) -> str:
    if value in (None, ""):
        return ""
    value = _localize_datetime(value)
    if not isinstance(value, datetime):
        return ""
    return persian_digits(value.strftime("%H:%M:%S"))


def format_jalali_datetime(value) -> str:
    if value in (None, ""):
        return "—"
    value = _localize_datetime(value)
    if not isinstance(value, datetime):
        return format_jalali_date(value)
    return f"{format_jalali_date(value)}  ـ  {format_jalali_time(value)}"
