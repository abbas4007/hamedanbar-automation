"""Small, dependency-free Jalali/Gregorian conversion helpers for admin forms."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta


_PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


_JALALI_BREAKS = (-61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178)


def _jalali_calculation(jy: int) -> tuple[int, int, int]:
    """Return Gregorian year, March day of Jalali new year, and leap index."""
    if not -61 <= jy < 3178:
        raise ValueError("سال شمسی خارج از محدوده محاسبه است.")
    gy = jy + 621
    leap_j = -14
    jp = _JALALI_BREAKS[0]
    jump = 0
    for jm in _JALALI_BREAKS[1:]:
        jump = jm - jp
        if jy < jm:
            break
        leap_j += (jump // 33) * 8 + ((jump % 33) // 4)
        jp = jm
    n = jy - jp
    leap_j += (n // 33) * 8 + (((n % 33) + 3) // 4)
    if (jump % 33) == 4 and (jump - n) == 4:
        leap_j += 1

    leap_g = (gy // 4) - ((((gy // 100) + 1) * 3) // 4) - 150
    march = 20 + leap_j - leap_g
    if (jump - n) < 6:
        n = n - jump + ((jump + 4) // 33) * 33
    leap = (((n + 1) % 33) - 1) % 4
    if leap == -1:
        leap = 4
    return gy, march, leap


def _jalali_to_gregorian_raw(jy: int, jm: int, jd: int) -> date:
    """Convert a Jalali date to Gregorian using the break-year calendar."""
    gy, march, _leap = _jalali_calculation(jy)
    days = ((jm - 1) * 31) if jm <= 7 else (186 + (jm - 7) * 30)
    return date(gy, 3, march) + timedelta(days=days + jd - 1)


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> date:
    if not 1300 <= jy <= 1500:
        raise ValueError("سال شمسی باید بین ۱۳۰۰ تا ۱۵۰۰ باشد.")
    if not 1 <= jm <= 12:
        raise ValueError("ماه شمسی معتبر نیست.")
    if jd < 1:
        raise ValueError("روز شمسی معتبر نیست.")

    month_max = 31 if jm <= 6 else 30
    if jm == 12:
        _gy, _march, leap_index = _jalali_calculation(jy)
        month_max = 30 if leap_index == 0 else 29
    if jd > month_max:
        raise ValueError("روز واردشده در این ماه شمسی وجود ندارد.")
    return _jalali_to_gregorian_raw(jy, jm, jd)


def gregorian_to_jalali(value: date) -> tuple[int, int, int]:
    guess = value.year - 621
    for jy in (guess - 1, guess, guess + 1):
        if not 1300 <= jy <= 1500:
            continue
        start = _jalali_to_gregorian_raw(jy, 1, 1)
        end = _jalali_to_gregorian_raw(jy + 1, 1, 1)
        if start <= value < end:
            offset = (value - start).days
            if offset < 186:
                month = offset // 31 + 1
                day = offset % 31 + 1
            else:
                offset -= 186
                month = offset // 30 + 7
                day = offset % 30 + 1
            return jy, month, day
    raise ValueError("تاریخ خارج از محدوده تبدیل شمسی است.")


def to_persian_digits(value: str) -> str:
    return str(value).translate(str.maketrans("0123456789", _PERSIAN_DIGITS))


def parse_jalali_datetime(value: str) -> datetime:
    """Accept Jalali YYYY/MM/DD HH:MM (Persian or Arabic digits)."""
    from django.core.exceptions import ValidationError
    from django.utils import timezone
    raw = str(value or "").strip().translate(_DIGIT_TRANSLATION)
    raw = raw.replace("٫", ".").replace("\u200e", "").replace("\u200f", "")
    match = re.fullmatch(
        r"\s*(?P<year>\d{4})\s*[/.-]\s*(?P<month>\d{1,2})\s*[/.-]\s*(?P<day>\d{1,2})"
        r"(?:[ T]+(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?)?\s*",
        raw,
    )
    if not match:
        # Accept ISO/Gregorian strings too in case the installed datepicker
        # submits its normalized target value rather than its visible Jalali value.
        iso_match = re.fullmatch(
            r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})[ T](?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?",
            raw,
        )
        if iso_match and 1900 <= int(iso_match.group("year")) <= 2200:
            groups = iso_match.groupdict()
            try:
                result = datetime(
                    int(groups["year"]), int(groups["month"]), int(groups["day"]),
                    int(groups["hour"]), int(groups["minute"]), int(groups.get("second") or 0),
                )
            except ValueError as exc:
                raise ValidationError("تاریخ یا ساعت واردشده معتبر نیست.") from exc
            return timezone.make_aware(result, timezone.get_current_timezone())
        raise ValidationError("تاریخ و ساعت را با تقویم شمسی وارد کنید؛ نمونه: ۱۴۰۵/۰۹/۰۲ ۰۸:۳۰")

    groups = match.groupdict()
    if groups.get("hour") is None:
        raise ValidationError("ساعت را نیز وارد کنید؛ نمونه: ۱۴۰۵/۰۹/۰۲ ۰۸:۳۰")
    try:
        year = int(groups["year"])
        month = int(groups["month"])
        day = int(groups["day"])
        hour = int(groups["hour"])
        minute = int(groups["minute"])
        second = int(groups.get("second") or 0)
        if 1900 <= year <= 2200:
            # A few datepicker builds may submit the normalized Gregorian target.
            gregorian_day = date(year, month, day)
        else:
            gregorian_day = jalali_to_gregorian(year, month, day)
        result = datetime.combine(
            gregorian_day,
            time(hour, minute, second),
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return timezone.make_aware(result, timezone.get_current_timezone())


def format_jalali_datetime(value: datetime) -> str:
    from django.utils import timezone

    local_value = timezone.localtime(value) if timezone.is_aware(value) else value
    year, month, day = gregorian_to_jalali(local_value.date())
    rendered = f"{year:04d}/{month:02d}/{day:02d} {local_value.hour:02d}:{local_value.minute:02d}"
    return to_persian_digits(rendered)
