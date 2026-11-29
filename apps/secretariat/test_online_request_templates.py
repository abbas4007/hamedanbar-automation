from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.secretariat.models import OnlineRequestTemplate


class OnlineRequestTemplateModelTests(TestCase):
    def make_template(self, **overrides):
        values = {
            "code": "loan_request",
            "title": "درخواست وام",
            "category": OnlineRequestTemplate.Category.FINANCIAL,
            "default_subject": "درخواست دریافت تسهیلات",
            "body_template": "<p>اینجانب [[member.full_name]] درخواست دارم.</p>",
            "fields_schema": [
                {"name": "amount", "label": "مبلغ درخواستی", "type": "number", "required": True},
                {"name": "reason", "label": "علت درخواست", "type": "textarea", "required": True},
            ],
            "required_documents": ["مدرک هویتی"],
            "is_active": True,
        }
        values.update(overrides)
        return OnlineRequestTemplate(**values)

    def test_valid_template_schema_passes_model_validation(self):
        template = self.make_template()
        template.full_clean()

    def test_duplicate_dynamic_field_names_are_rejected(self):
        template = self.make_template(fields_schema=[
            {"name": "reason", "label": "علت اول", "type": "text"},
            {"name": "reason", "label": "علت دوم", "type": "textarea"},
        ])
        with self.assertRaises(ValidationError):
            template.full_clean()

    def test_unsupported_dynamic_field_type_is_rejected(self):
        template = self.make_template(fields_schema=[
            {"name": "reason", "label": "علت", "type": "file_upload"},
        ])
        with self.assertRaises(ValidationError):
            template.full_clean()

    def test_select_field_requires_valid_options(self):
        template = self.make_template(fields_schema=[
            {"name": "kind", "label": "نوع", "type": "select", "options": []},
        ])
        with self.assertRaises(ValidationError):
            template.full_clean()

    def test_active_template_requires_default_body(self):
        template = self.make_template(body_template="")
        with self.assertRaises(ValidationError):
            template.full_clean()

    def test_invalid_document_schema_is_rejected(self):
        template = self.make_template(required_documents=["تصویر کارت", 123])
        with self.assertRaises(ValidationError):
            template.full_clean()
