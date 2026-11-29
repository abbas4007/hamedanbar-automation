from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase
from django.utils import timezone

from .forms import AssignDeliveryForm, LetterDraftForm, RouteDeliveryForm
from .jalali_forms import JalaliDateField, JalaliDateTimeField
from .templatetags.jalali_tags import jalali_date, jalali_datetime, jalali_format


class JalaliTemplateFormattingIntegrationTests(SimpleTestCase):
    def test_date_uses_jalali_calendar_and_persian_digits(self):
        self.assertEqual(jalali_date(date(2024, 3, 20)), "۱۴۰۳/۰۱/۰۱")
        self.assertEqual(jalali_format(date(2024, 3, 20), "Y-m-d"), "۱۴۰۳-۰۱-۰۱")

    def test_datetime_format_preserves_requested_pattern(self):
        value = timezone.make_aware(
            datetime(2024, 3, 20, 9, 7, 5),
            ZoneInfo("Asia/Tehran"),
        )
        self.assertEqual(
            jalali_format(value, "Y/m/d - H:i:s"),
            "۱۴۰۳/۰۱/۰۱ - ۰۹:۰۷:۰۵",
        )
        self.assertEqual(jalali_datetime(value), "۱۴۰۳/۰۱/۰۱، ۰۹:۰۷")

    def test_weekday_for_1403_01_01_is_wednesday(self):
        self.assertEqual(jalali_format(date(2024, 3, 20), "l"), "چهارشنبه")
        self.assertEqual(jalali_format(date(2024, 3, 20), "w"), "۳")


class JalaliSecretariatFormIntegrationTests(SimpleTestCase):
    def test_letter_sender_date_uses_jalali_field(self):
        field = LetterDraftForm.base_fields["sender_date"]
        self.assertIsInstance(field, JalaliDateField)
        self.assertEqual(field.widget.input_type, "text")
        self.assertIn("data-jdp", field.widget.attrs)

    def test_routing_form_does_not_expose_action_deadline(self):
        self.assertNotIn("due_at", RouteDeliveryForm.base_fields)

    def test_employee_assignment_form_does_not_expose_action_deadline(self):
        self.assertNotIn("due_at", AssignDeliveryForm.base_fields)


class JalaliFormParsingTests(SimpleTestCase):
    def test_persian_jalali_digits_convert_to_gregorian_date_for_database(self):
        self.assertEqual(JalaliDateField().clean("۱۴۰۳/۰۱/۰۱"), date(2024, 3, 20))

    def test_jalali_datetime_input_converts_to_aware_datetime(self):
        value = JalaliDateTimeField().clean("۱۴۰۳/۰۱/۰۱ ۰۹:۰۷")
        self.assertEqual(value.date(), date(2024, 3, 20))
        self.assertEqual((value.hour, value.minute), (9, 7))
        self.assertTrue(timezone.is_aware(value))
