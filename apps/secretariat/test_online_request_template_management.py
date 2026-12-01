
import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.accounts.templatetags.staff_management_tags import (
    can_manage_online_request_templates,
)
from apps.organizations.models import Association, StaffMembership

from .models import OnlineRequestTemplate

User = get_user_model()


class OnlineRequestTemplateManagementTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(
            name="کانون آزمایشی مدیریت قالب",
            code="TPL-MGMT-TEST",
        )

        self.manager_group, _ = Group.objects.get_or_create(
            name=MANAGERS_GROUP_NAME
        )
        self.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )

        self.manager = User.objects.create_user(
            username="template_manager",
            password="test-password",
        )
        self.manager.groups.add(self.manager_group)

        StaffMembership.objects.create(
            user=self.manager,
            association=self.association,
            employee_number="TPL-MGMT-001",
            status=StaffMembership.Status.ACTIVE,
        )

        self.employee = User.objects.create_user(
            username="template_employee",
            password="test-password",
        )
        self.employee.groups.add(self.employee_group)

        StaffMembership.objects.create(
            user=self.employee,
            association=self.association,
            employee_number="TPL-MGMT-002",
            status=StaffMembership.Status.ACTIVE,
        )

        self.superuser = User.objects.create_user(
            username="template_superuser",
            password="test-password",
        )
        self.superuser.is_superuser = True
        self.superuser.is_staff = True
        self.superuser.save(update_fields=("is_superuser", "is_staff"))

    def form_data(self, **overrides):
        data = {
            "code": "address_change",
            "title": "تغییر نشانی",
            "category": OnlineRequestTemplate.Category.ADMINISTRATIVE,
            "description": "درخواست اصلاح نشانی دفتر",
            "default_subject": "درخواست ثبت تغییر نشانی",
            "body_template": (
                "<p>اینجانب [[member.full_name]] "
                "درخواست ثبت تغییر نشانی دارم.</p>"
            ),
            "is_active": "on",
            "sort_order": "20",
            "fields_schema_json": json.dumps(
                [
                    {
                        "name": "new_address",
                        "label": "نشانی جدید",
                        "type": "textarea",
                        "required": True,
                    }
                ],
                ensure_ascii=False,
            ),
            "required_documents_text": "تصویر کارت عضویت\nمدرک نشانی",
            "expected_version": "",
        }
        data.update(overrides)
        return data

    def create_template(self, code="address_change"):
        return OnlineRequestTemplate.objects.create(
            code=code,
            title="تغییر نشانی",
            category=OnlineRequestTemplate.Category.ADMINISTRATIVE,
            default_subject="درخواست ثبت تغییر نشانی",
            body_template="<p>متن اولیه</p>",
        )

    def test_only_superuser_sees_template_management_menu(self):
        self.assertTrue(
            can_manage_online_request_templates(self.superuser)
        )
        self.assertFalse(
            can_manage_online_request_templates(self.manager)
        )
        self.assertFalse(
            can_manage_online_request_templates(self.employee)
        )

    def test_superuser_can_open_panel(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse("secretariat:online_request_template_list")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "مدیریت انواع درخواست")
        self.assertContains(response, "افزودن نوع درخواست")

    def test_manager_cannot_open_or_create_templates(self):
        self.client.force_login(self.manager)

        response = self.client.get(
            reverse("secretariat:online_request_template_list")
        )
        self.assertEqual(response.status_code, 403)

        response = self.client.post(
            reverse("secretariat:online_request_template_create"),
            self.form_data(),
        )
        self.assertEqual(response.status_code, 403)

        self.assertFalse(
            OnlineRequestTemplate.objects.filter(
                code="address_change"
            ).exists()
        )

    def test_regular_employee_cannot_open_panel(self):
        self.client.force_login(self.employee)

        response = self.client.get(
            reverse("secretariat:online_request_template_list")
        )

        self.assertEqual(response.status_code, 403)

    def test_manager_cannot_edit_or_deactivate_template(self):
        template = self.create_template()
        self.client.force_login(self.manager)

        data = self.form_data(
            title="تغییر غیرمجاز",
            code="attempted_change",
        )
        data["expected_version"] = str(template.version)

        response = self.client.post(
            reverse(
                "secretariat:online_request_template_edit",
                args=[template.pk],
            ),
            data,
        )
        self.assertEqual(response.status_code, 403)

        response = self.client.post(
            reverse(
                "secretariat:online_request_template_toggle",
                args=[template.pk],
            )
        )
        self.assertEqual(response.status_code, 403)

        template.refresh_from_db()
        self.assertEqual(template.title, "تغییر نشانی")
        self.assertTrue(template.is_active)
        self.assertEqual(template.version, 1)

    def test_superuser_can_create_template_with_fields_and_documents(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse("secretariat:online_request_template_create"),
            self.form_data(),
        )

        self.assertRedirects(
            response,
            reverse("secretariat:online_request_template_list"),
        )

        template = OnlineRequestTemplate.objects.get(
            code="address_change"
        )
        self.assertEqual(
            template.fields_schema[0]["name"],
            "new_address",
        )
        self.assertEqual(
            template.required_documents,
            ["تصویر کارت عضویت", "مدرک نشانی"],
        )
        self.assertEqual(template.version, 1)

    def test_superuser_can_edit_template_and_code_remains_immutable(self):
        template = self.create_template()

        self.client.force_login(self.superuser)

        data = self.form_data(
            title="تغییر نشانی دفتر",
            code="attempted_change",
        )
        data["expected_version"] = str(template.version)

        response = self.client.post(
            reverse(
                "secretariat:online_request_template_edit",
                args=[template.pk],
            ),
            data,
        )

        self.assertRedirects(
            response,
            reverse("secretariat:online_request_template_list"),
        )

        template.refresh_from_db()
        self.assertEqual(template.code, "address_change")
        self.assertEqual(template.title, "تغییر نشانی دفتر")
        self.assertEqual(template.version, 2)

    def test_stale_edit_does_not_overwrite_newer_template_version(self):
        template = self.create_template("stale_edit")
        self.client.force_login(self.superuser)

        data = self.form_data(
            code="stale_edit",
            title="تغییر قدیمی",
        )
        data["expected_version"] = str(template.version + 1)

        response = self.client.post(
            reverse(
                "secretariat:online_request_template_edit",
                args=[template.pk],
            ),
            data,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "این قالب در نشست دیگری تغییر کرده است",
        )

        template.refresh_from_db()
        self.assertEqual(template.title, "تغییر نشانی")
        self.assertEqual(template.version, 1)

    def test_superuser_deactivation_preserves_template_row(self):
        template = self.create_template("inactive_test")
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse(
                "secretariat:online_request_template_toggle",
                args=[template.pk],
            )
        )

        self.assertRedirects(
            response,
            reverse("secretariat:online_request_template_list"),
        )

        template.refresh_from_db()
        self.assertFalse(template.is_active)
        self.assertEqual(template.version, 2)
        self.assertTrue(
            OnlineRequestTemplate.objects.filter(
                pk=template.pk
            ).exists()
        )
