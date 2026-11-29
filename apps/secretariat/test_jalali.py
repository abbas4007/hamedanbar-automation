from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from .jalali_forms import JalaliDateField, JalaliDateInput, JalaliDateTimeField, JalaliDateTimeInput
from .templatetags.jalali_tags import jalali_date, jalali_datetime, jalali_format


class JalaliDateFieldTests(SimpleTestCase):
    def test_persian_digits_convert_to_gregorian_date(self):
        self.assertEqual(JalaliDateField().clean("۱۴۰۳/۰۱/۰۱"), date(2024, 3, 20))

    def test_arabic_indic_digits_are_accepted(self):
        self.assertEqual(JalaliDateField().clean("١٤٠٣/٠١/٠١"), date(2024, 3, 20))

    def test_old_gregorian_iso_date_remains_accepted(self):
        self.assertEqual(JalaliDateField().clean("2024-03-20"), date(2024, 3, 20))

    def test_invalid_jalali_date_is_rejected(self):
        with self.assertRaises(ValidationError):
            JalaliDateField().clean("۱۴۰۵/۱۳/۰۱")

    def test_widget_renders_initial_value_as_persian_jalali(self):
        self.assertEqual(
            JalaliDateInput().format_value(date(2024, 3, 20)),
            "۱۴۰۳/۰۱/۰۱",
        )


class JalaliDateTimeFieldTests(SimpleTestCase):
    @override_settings(USE_TZ=True)
    def test_jalali_datetime_is_converted_and_made_aware(self):
        with timezone.override(ZoneInfo("Asia/Tehran")):
            result = JalaliDateTimeField().clean("۱۴۰۳/۰۱/۰۱ ۰۹:۳۰")

        self.assertTrue(timezone.is_aware(result))
        self.assertEqual(
            timezone.localtime(result).replace(tzinfo=None),
            datetime(2024, 3, 20, 9, 30),
        )

    @override_settings(USE_TZ=True)
    def test_old_gregorian_datetime_input_remains_accepted(self):
        with timezone.override(ZoneInfo("Asia/Tehran")):
            result = JalaliDateTimeField().clean("2024-03-20T09:30")
        self.assertEqual(
            timezone.localtime(result).replace(tzinfo=None),
            datetime(2024, 3, 20, 9, 30),
        )

    def test_seconds_are_optional(self):
        with timezone.override(ZoneInfo("Asia/Tehran")):
            result = JalaliDateTimeField().clean("۱۴۰۳/۰۱/۰۱ ۰۹:۳۰:۱۵")
        self.assertEqual(timezone.localtime(result).second, 15)

    def test_widget_renders_initial_datetime_as_jalali(self):
        aware_value = timezone.make_aware(
            datetime(2024, 3, 20, 9, 30),
            ZoneInfo("Asia/Tehran"),
        )
        self.assertEqual(
            JalaliDateTimeInput().format_value(aware_value),
            "۱۴۰۳/۰۱/۰۱ ۰۹:۳۰",
        )


class JalaliTemplateFilterTests(SimpleTestCase):
    def test_date_filter_returns_persian_jalali_date(self):
        self.assertEqual(jalali_date(date(2024, 3, 20)), "۱۴۰۳/۰۱/۰۱")

    def test_datetime_filter_returns_persian_jalali_date_and_time(self):
        value = timezone.make_aware(
            datetime(2024, 3, 20, 9, 30),
            ZoneInfo("Asia/Tehran"),
        )
        self.assertEqual(jalali_datetime(value), "۱۴۰۳/۰۱/۰۱، ۰۹:۳۰")

    def test_day_of_year_token_accepts_datetime_values(self):
        value = timezone.make_aware(
            datetime(2024, 3, 21, 9, 30),
            ZoneInfo("Asia/Tehran"),
        )
        self.assertEqual(jalali_format(value, "z"), "۱")

    def test_day_of_year_token_accepts_date_values(self):
        self.assertEqual(jalali_format(date(2024, 3, 21), "z"), "۱")
