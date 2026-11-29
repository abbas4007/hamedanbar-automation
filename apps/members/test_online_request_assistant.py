import json
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.members.online_request_assistant import validate_template_answers


class OnlineRequestTemplateAnswerValidationTests(SimpleTestCase):
    def make_template(self, fields):
        return SimpleNamespace(fields_schema=fields)

    def test_required_text_and_number_fields_are_normalised(self):
        template = self.make_template([
            {"name": "reason", "label": "علت", "type": "textarea", "required": True},
            {"name": "amount", "label": "مبلغ", "type": "number", "required": True},
        ])
        result = validate_template_answers(template, json.dumps({"reason": "  خرید تجهیزات  ", "amount": "۱۲۳٬۴۵۰"}))
        self.assertEqual(result["reason"], "خرید تجهیزات")
        self.assertEqual(result["amount"], "123450")

    def test_missing_required_field_is_rejected(self):
        template = self.make_template([
            {"name": "reason", "label": "علت درخواست", "type": "text", "required": True},
        ])
        with self.assertRaises(ValidationError):
            validate_template_answers(template, "{}")

    def test_unknown_field_is_rejected(self):
        template = self.make_template([
            {"name": "reason", "label": "علت", "type": "text"},
        ])
        with self.assertRaises(ValidationError):
            validate_template_answers(template, {"admin": True})

    def test_select_value_must_be_in_declared_options(self):
        template = self.make_template([
            {"name": "recipient", "label": "مخاطب", "type": "select", "required": True,
             "options": [{"value": "bank", "label": "بانک"}]},
        ])
        with self.assertRaises(ValidationError):
            validate_template_answers(template, {"recipient": "court"})

    def test_required_checkbox_must_be_checked(self):
        template = self.make_template([
            {"name": "confirm", "label": "تأیید", "type": "checkbox", "required": True},
        ])
        with self.assertRaises(ValidationError):
            validate_template_answers(template, {"confirm": False})

    def test_non_finite_and_negative_numbers_are_rejected(self):
        template = self.make_template([
            {"name": "amount", "label": "مبلغ", "type": "number", "required": True},
        ])
        for value in ("NaN", "-10", "Infinity"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_template_answers(template, {"amount": value})
