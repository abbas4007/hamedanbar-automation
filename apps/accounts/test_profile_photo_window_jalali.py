from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import timezone

from .jalali_datetime_utils import (
    format_jalali_datetime,
    gregorian_to_jalali,
    jalali_to_gregorian,
    parse_jalali_datetime,
)


class ProfilePhotoWindowJalaliDateTests(SimpleTestCase):
    def test_known_jalali_dates_convert_to_gregorian(self):
        self.assertEqual(jalali_to_gregorian(1403, 1, 1), date(2024, 3, 20))
        self.assertEqual(jalali_to_gregorian(1405, 9, 2), date(2026, 11, 23))

    def test_gregorian_date_converts_back_to_jalali(self):
        self.assertEqual(gregorian_to_jalali(date(2026, 11, 23)), (1405, 9, 2))

    def test_jalali_leap_day_is_accepted_and_non_leap_day_is_rejected(self):
        self.assertEqual(jalali_to_gregorian(1403, 12, 30), date(2025, 3, 20))
        with self.assertRaises(ValueError):
            jalali_to_gregorian(1404, 12, 30)

    def test_persian_digits_and_time_are_parsed_as_local_datetime(self):
        with timezone.override("Asia/Tehran"):
            result = parse_jalali_datetime("۱۴۰۵/۰۹/۰۲ ۰۸:۳۰")
            local_result = timezone.localtime(result)
            self.assertEqual(local_result.replace(tzinfo=None), datetime(2026, 11, 23, 8, 30))
            self.assertEqual(format_jalali_datetime(result), "۱۴۰۵/۰۹/۰۲ ۰۸:۳۰")

    def test_invalid_jalali_date_is_rejected(self):
        with self.assertRaises(ValidationError):
            parse_jalali_datetime("۱۴۰۵/۱۲/۳۰ ۱۲:۰۰")

    def test_gregorian_target_datetime_from_datepicker_is_accepted(self):
        with timezone.override("Asia/Tehran"):
            result = parse_jalali_datetime("2026-11-23 08:30")
            self.assertEqual(timezone.localtime(result).replace(tzinfo=None), datetime(2026, 11, 23, 8, 30))
