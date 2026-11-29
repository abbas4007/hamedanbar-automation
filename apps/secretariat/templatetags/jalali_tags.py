"""Persian/Jalali date formatting filters for all project templates."""
from datetime import date, datetime

import jdatetime
from django import template
from django.utils import timezone

register = template.Library()
_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_MONTHS = (
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
)
_WEEKDAYS = (
    "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه",
)
_SHORT_WEEKDAYS = ("دوش", "سه", "چه", "پن", "جم", "شن", "یک")


def _as_jalali(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return jdatetime.datetime.fromgregorian(datetime=value)
    if isinstance(value, date):
        return jdatetime.date.fromgregorian(date=value)
    return None


def _persian_digits(value):
    return str(value).translate(_DIGITS)


def _jalali_month_days(year, month):
    if month <= 6:
        return 31
    if month <= 11:
        return 30
    try:
        jdatetime.date(year, 12, 30)
        return 30
    except ValueError:
        return 29


def _format_value(value, token):
    """Render the common Django date-format tokens against a Jalali value."""
    year, month, day = value.year, value.month, value.day
    hour = getattr(value, "hour", 0)
    minute = getattr(value, "minute", 0)
    second = getattr(value, "second", 0)
    month_name = _MONTHS[month - 1]
    # Use the Gregorian counterpart for a stable Monday=0 weekday index.
    weekday = value.togregorian().weekday()
    # `value` can be jdatetime.datetime or jdatetime.date.  Build a pure
    # Jalali date before date arithmetic: subtracting a jdatetime.date from
    # a jdatetime.datetime raises TypeError, and this mapping is evaluated
    # eagerly for every format token (not only when the requested token is z).
    jalali_day = jdatetime.date(year, month, day)
    day_of_year = (jalali_day - jdatetime.date(year, 1, 1)).days
    tokens = {
        "Y": f"{year:04d}",
        "y": f"{year % 100:02d}",
        "m": f"{month:02d}",
        "n": str(month),
        "d": f"{day:02d}",
        "j": str(day),
        "F": month_name,
        "M": month_name[:3],
        "l": _WEEKDAYS[weekday],
        "D": _SHORT_WEEKDAYS[weekday],
        # Django's w: Sunday=0; Python/jdatetime weekday: Monday=0.
        "w": str((weekday + 1) % 7),
        "z": str(day_of_year),
        "t": str(_jalali_month_days(year, month)),
        "L": "1" if _jalali_month_days(year, 12) == 30 else "0",
        "H": f"{hour:02d}",
        "G": str(hour),
        "h": f"{(hour % 12 or 12):02d}",
        "g": str(hour % 12 or 12),
        "i": f"{minute:02d}",
        "s": f"{second:02d}",
        "a": "ق.ظ" if hour < 12 else "ب.ظ",
        "A": "قبل‌ازظهر" if hour < 12 else "بعدازظهر",
    }
    return tokens.get(token, token)


def _format_jalali(value, format_string="Y/m/d"):
    converted = _as_jalali(value)
    if converted is None:
        return ""

    format_string = {
        "DATE_FORMAT": "Y/m/d",
        "SHORT_DATE_FORMAT": "Y/m/d",
        "DATETIME_FORMAT": "Y/m/d H:i:s",
        "SHORT_DATETIME_FORMAT": "Y/m/d H:i",
    }.get(str(format_string), format_string)

    output = []
    escaped = False
    for char in str(format_string or "Y/m/d"):
        if escaped:
            output.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        else:
            output.append(_format_value(converted, char))
    if escaped:
        output.append("\\")
    return _persian_digits("".join(output))


@register.filter(name="jalali_format")
def jalali_format(value, format_string="Y/m/d"):
    """Format date/datetime values with Django-style tokens, in Jalali."""
    return _format_jalali(value, format_string)


@register.filter(name="jalali_date")
def jalali_date(value):
    return _format_jalali(value, "Y/m/d")


@register.filter(name="jalali_datetime")
def jalali_datetime(value):
    if isinstance(value, datetime):
        return _format_jalali(value, "Y/m/d، H:i")
    return _format_jalali(value, "Y/m/d")


@register.filter(name="jalali_datetime_seconds")
def jalali_datetime_seconds(value):
    if isinstance(value, datetime):
        return _format_jalali(value, "Y/m/d، H:i:s")
    return _format_jalali(value, "Y/m/d")


@register.filter(name="jalali_time")
def jalali_time(value):
    if isinstance(value, datetime):
        return _format_jalali(value, "H:i")
    return ""
