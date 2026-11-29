from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.members.online_request_assistant import validate_template_answers
from apps.members.online_request_forms import OnlineRequestSubmissionForm
from apps.secretariat.models import OnlineRequestTemplate


class ContactTemplateValidationTests(SimpleTestCase):
    def setUp(self):
        self.template = SimpleNamespace(
            code="contact_information_change",
            fields_schema=[
                {"name": "new_office_address", "label": "نشانی جدید", "type": "textarea", "required": False},
                {"name": "new_fixed_phone", "label": "تلفن ثابت", "type": "text", "required": False},
                {"name": "new_mobile", "label": "همراه", "type": "text", "required": False},
                {"name": "effective_date", "label": "تاریخ", "type": "date", "required": False},
            ],
        )

    def test_contact_request_requires_at_least_one_actual_change(self):
        with self.assertRaises(ValidationError):
            validate_template_answers(self.template, {})

    def test_contact_request_accepts_one_changed_field(self):
        cleaned = validate_template_answers(self.template, {"new_mobile": "09120000000"})
        self.assertEqual(cleaned["new_mobile"], "09120000000")


class OnlineRequestTemplateCatalogRevisionTests(TestCase):
    def make_template(self, code, **overrides):
        values = {
            "code": code,
            "title": f"قالب {code}",
            "category": OnlineRequestTemplate.Category.ADMINISTRATIVE,
            "default_subject": "درخواست نمونه",
            "body_template": "<p>[[field:details]]</p>",
            "fields_schema": [
                {"name": "details", "label": "شرح درخواست", "type": "textarea", "required": True}
            ],
            "is_active": True,
            "version": 1,
        }
        values.update(overrides)
        return OnlineRequestTemplate.objects.create(**values)

    def test_revision_hides_retired_choices_and_adds_contact_template(self):
        internship = self.make_template("internship_license")
        supervisor = self.make_template("supervisor")
        generic = self.make_template("transfer")

        call_command("update_online_request_templates")

        internship.refresh_from_db()
        supervisor.refresh_from_db()
        generic.refresh_from_db()
        self.assertFalse(internship.is_active)
        self.assertFalse(supervisor.is_active)
        self.assertNotIn("details", [item["name"] for item in generic.fields_schema])
        self.assertEqual(generic.version, 2)
        self.assertTrue(OnlineRequestTemplate.objects.filter(code="contact_information_change", is_active=True).exists())

        form = OnlineRequestSubmissionForm()
        choices = dict(form.fields["request_type"].choices)
        self.assertNotIn("internship_license", choices)
        self.assertNotIn("supervisor", choices)
        self.assertIn("contact_information_change", choices)

    def test_revision_does_not_overwrite_manager_edited_template(self):
        custom = self.make_template("complaint", version=2)
        call_command("update_online_request_templates")
        custom.refresh_from_db()
        self.assertEqual(custom.version, 2)
        self.assertEqual(custom.fields_schema[0]["name"], "details")
