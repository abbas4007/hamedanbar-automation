"""Jalali-aware Django form fields for the secretariat application.

The database continues to use Python's Gregorian date/datetime types. Only the
form boundary accepts and displays Jalali values.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time

import jdatetime
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)
_DATE_PATTERN = re.compile(r"^(?P<year>\d{4})(?P<separator>[/.-])(?P<month>\d{1,2})(?P=separator)(?P<day>\d{1,2})$")
_TIME_PATTERN = re.compile(r"^(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?$")


def normalize_digits(value: str) -> str:
    """Convert Persian/Arabic digits and normalize common invisible chars."""
    return (
        str(value)
        .translate(_DIGIT_TRANSLATION)
        .replace("\u200e", "")
        .replace("\u200f", "")
        .replace("\u202a", "")
        .replace("\u202c", "")
        .replace("\u00a0", " ")
        .strip()
    )


def _parse_date_text(value: str) -> date:
    """Parse accepted date formats without guessing the calendar system.

    Jalali inputs must use a plausible Jalali year (1300..1500). Gregorian
    compatibility is intentionally limited to ISO YYYY-MM-DD, so a value such
    as 2026/11/19 cannot silently become a Jalali year 2026.
    """
    value = normalize_digits(value)
    match = _DATE_PATTERN.fullmatch(value)
    if not match:
        raise ValueError("Invalid date format")

    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    separator = match.group("separator")

    if separator == "-" and year >= 1600:
        try:
            return date(year, month, day)
        except ValueError as exc:
            raise ValueError("Invalid Gregorian date") from exc

    if not 1300 <= year <= 1500:
        raise ValueError("Jalali year must be between 1300 and 1500")

    try:
        return jdatetime.date(year, month, day).togregorian()
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("Invalid Jalali date") from exc


def _to_jalali_date(value: date) -> jdatetime.date:
    return jdatetime.date.fromgregorian(date=value)


def _to_jalali_datetime(value: datetime) -> jdatetime.datetime:
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return jdatetime.datetime.fromgregorian(datetime=value)


def _persian_digits(value: str) -> str:
    return value.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


class JalaliDateInput(forms.TextInput):
    """Text input enhanced by the Jalali calendar date picker."""

    def __init__(self, attrs=None):
        defaults = {
            "class": "form-control jalali-date-input",
            "data-jdp": "",
            "data-jdp-only-date": "",
            "autocomplete": "off",
            "inputmode": "numeric",
            "dir": "ltr",
            "placeholder": "۱۴۰۵/۰۸/۲۵",
        }
        defaults.update(attrs or {})
        super().__init__(attrs=defaults)

    def format_value(self, value):
        if isinstance(value, datetime):
            jalali_value = _to_jalali_datetime(value)
            return _persian_digits(
                f"{jalali_value.year:04d}/{jalali_value.month:02d}/{jalali_value.day:02d}"
            )
        if isinstance(value, date):
            jalali_value = _to_jalali_date(value)
            return _persian_digits(
                f"{jalali_value.year:04d}/{jalali_value.month:02d}/{jalali_value.day:02d}"
            )
        return super().format_value(value)


class JalaliDateTimeInput(forms.TextInput):
    """Combined Jalali date + 24-hour time input (minute precision)."""

    def __init__(self, attrs=None):
        defaults = {
            "class": "form-control jalali-datetime-input",
            "data-jdp": "",
            "data-jdp-has-second": "false",
            "autocomplete": "off",
            "inputmode": "numeric",
            "dir": "ltr",
            "placeholder": "۱۴۰۵/۰۸/۲۵ ۱۴:۳۰",
        }
        defaults.update(attrs or {})
        super().__init__(attrs=defaults)

    def format_value(self, value):
        if isinstance(value, date) and not isinstance(value, datetime):
            value = datetime.combine(value, time.min)
        if isinstance(value, datetime):
            jalali_value = _to_jalali_datetime(value)
            return _persian_digits(
                f"{jalali_value.year:04d}/{jalali_value.month:02d}/{jalali_value.day:02d} "
                f"{jalali_value.hour:02d}:{jalali_value.minute:02d}"
            )
        return super().format_value(value)


class JalaliDateField(forms.DateField):
    default_error_messages = {
        **forms.DateField.default_error_messages,
        "invalid": "تاریخ شمسی را به‌صورت سال/ماه/روز وارد کنید؛ مانند ۱۴۰۵/۰۸/۲۵.",
    }

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", JalaliDateInput)
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return _parse_date_text(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValidationError(self.error_messages["invalid"], code="invalid") from exc


class JalaliDateTimeField(forms.DateTimeField):
    default_error_messages = {
        **forms.DateTimeField.default_error_messages,
        "invalid": "تاریخ و زمان شمسی را به‌صورت سال/ماه/روز ساعت:دقیقه وارد کنید؛ مانند ۱۴۰۵/۰۸/۲۵ ۱۴:۳۰.",
    }

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", JalaliDateTimeInput)
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, datetime):
            result = value
        elif isinstance(value, date):
            result = datetime.combine(value, time.min)
        else:
            normalized = normalize_digits(value)
            parts = normalized.replace("T", " ", 1).split()
            if len(parts) != 2:
                raise ValidationError(self.error_messages["invalid"], code="invalid")
            date_text, time_text = parts
            time_match = _TIME_PATTERN.fullmatch(time_text)
            if not time_match:
                raise ValidationError(self.error_messages["invalid"], code="invalid")
            try:
                gregorian_date = _parse_date_text(date_text)
                hour = int(time_match.group("hour"))
                minute = int(time_match.group("minute"))
                second = int(time_match.group("second") or 0)
                selected_time = time(hour, minute, second)
                result = datetime.combine(gregorian_date, selected_time)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValidationError(self.error_messages["invalid"], code="invalid") from exc

        if settings.USE_TZ and timezone.is_naive(result):
            result = timezone.make_aware(result, timezone.get_current_timezone())
        return result
