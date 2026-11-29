from datetime import date
from pathlib import Path

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from .forms import AssignDeliveryForm, LetterIntakeForm, RouteDeliveryForm
from .jalali_forms import JalaliDateField, JalaliDateTimeField
from .member_delivery_forms import SendToMemberForm
from .models import Delivery
from .templatetags.jalali_tags import jalali_format


class RemovedActionDeadlineTests(SimpleTestCase):
    def test_delivery_model_and_all_routing_forms_have_no_deadline(self):
        self.assertNotIn("due_at", {field.name for field in Delivery._meta.get_fields()})
        for form_class in (LetterIntakeForm, RouteDeliveryForm, AssignDeliveryForm, SendToMemberForm):
            self.assertNotIn("due_at", form_class.base_fields)


class JalaliDateParsingRegressionTests(SimpleTestCase):
    def test_jalali_date_converts_to_gregorian_for_database(self):
        self.assertEqual(JalaliDateField().clean("۱۴۰۳/۰۱/۰۱"), date(2024, 3, 20))

    def test_slash_separated_gregorian_year_is_rejected(self):
        with self.assertRaises(ValidationError):
            JalaliDateField().clean("2026/11/19")

    def test_iso_gregorian_date_is_still_accepted(self):
        self.assertEqual(JalaliDateField().clean("2026-11-19"), date(2026, 11, 19))

    def test_invalid_jalali_year_is_rejected(self):
        with self.assertRaises(ValidationError):
            JalaliDateField().clean("۱۵۰۱/۰۱/۰۱")

    def test_datetime_parser_rejects_slash_separated_gregorian_year(self):
        with self.assertRaises(ValidationError):
            JalaliDateTimeField().clean("2026/11/19 10:30")


class JalaliCalendarRegressionTests(SimpleTestCase):
    def test_calendar_weekday_for_1403_01_01_is_wednesday(self):
        self.assertEqual(jalali_format(date(2024, 3, 20), "l"), "چهارشنبه")
        self.assertEqual(jalali_format(date(2024, 3, 20), "w"), "۳")

    def test_picker_uses_separate_intake_and_legacy_selectors(self):
        script = Path(__file__).parent / "static/secretariat/js/jalali-datepicker-init.js"
        source = script.read_text(encoding="utf-8")

        self.assertIn(
            'const INTAKE_DATE_INPUTS = "form.intake-form input.jalali-date-input";',
            source,
        )
        self.assertIn('const LEGACY_DATE_INPUTS = "input[data-jdp]";', source)
        self.assertNotIn("form.intake-form input[data-jdp]", source)
        self.assertIn("function changeMonth(picker, delta)", source)
        self.assertIn("function changeYear(picker, delta)", source)
        self.assertIn("function getJalaliYearMonths(jalaliYear)", source)
        self.assertIn("function initializeIntakeDateInput(input)", source)
        self.assertIn("function initializeLegacyDatepickers()", source)
        self.assertIn("function initializeIntakeInputs(root)", source)
