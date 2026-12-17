from django.contrib import admin
from django.test import TestCase

from apps.organizations.admin import OrganizationalPositionAdmin
from apps.organizations.appointment_admin_forms import OrganizationalPositionAdminForm
from apps.organizations.appointment_models import OrganizationalPosition
from apps.organizations.models import Association
from apps.accounts.staff_organization_forms import OrganizationalPositionManagementForm


class OrganizationalPositionInternalCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.association = Association.objects.create(
            name="کانون آزمایشی",
            code="HMB-ORG-POSITION-CODE-TEST",
            is_active=True,
        )

    def test_new_positions_receive_an_internal_code_automatically(self):
        position = OrganizationalPosition.objects.create(
            association=self.association,
            title="کارشناس فناوری اطلاعات",
            allow_members=True,
            allow_staff=False,
        )

        self.assertRegex(position.code, r"^position-[0-9a-f]{32}$")

    def test_same_title_can_be_saved_without_code_collision(self):
        first = OrganizationalPosition.objects.create(
            association=self.association,
            title="کارشناس واحد",
            allow_members=True,
            allow_staff=False,
        )
        second = OrganizationalPosition.objects.create(
            association=self.association,
            title="کارشناس واحد",
            allow_members=True,
            allow_staff=False,
        )

        self.assertNotEqual(first.code, second.code)

    def test_existing_system_codes_are_preserved(self):
        system_positions = (
            ("internal_manager", "مدیر داخلی"),
            ("president", "رئیس کانون"),
        )
        for code, title in system_positions:
            with self.subTest(code=code):
                position = OrganizationalPosition.objects.create(
                    association=self.association,
                    code=code,
                    title=title,
                    scope=OrganizationalPosition.Scope.ASSOCIATION,
                    allow_staff=True,
                )
                position.refresh_from_db()
                self.assertEqual(position.code, code)

    def test_neither_admin_nor_staff_form_exposes_the_technical_code(self):
        admin_form = OrganizationalPositionAdminForm()
        staff_form = OrganizationalPositionManagementForm()

        self.assertNotIn("code", admin_form.fields)
        self.assertNotIn("code", staff_form.fields)

    def test_management_form_can_create_a_position_without_code_input(self):
        form = OrganizationalPositionAdminForm(data={
            "association": str(self.association.pk),
            "title": "مسئول فناوری اطلاعات",
            "scope": OrganizationalPosition.Scope.UNIT,
            "unit_type": "department",
            "max_active_holders": "",
            "is_active": "on",
        })

        self.assertTrue(form.is_valid(), form.errors)
        position = form.save()

        self.assertRegex(position.code, r"^position-[0-9a-f]{32}$")
        self.assertTrue(position.allow_members)
        self.assertFalse(position.allow_staff)

    def test_django_admin_does_not_expose_internal_code_as_readonly_field(self):
        model_admin = OrganizationalPositionAdmin(OrganizationalPosition, admin.site)
        position = OrganizationalPosition(
            association=self.association,
            title="مدیر واحد آزمایشی",
            allow_staff=True,
        )

        readonly_fields = model_admin.get_readonly_fields(request=None, obj=position)
        self.assertNotIn("code", readonly_fields)


    # HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: operator forms are member-only; legacy flags are preserved.
    def test_position_definition_form_hides_both_eligibility_flags(self):
        form = OrganizationalPositionAdminForm()
        self.assertNotIn("allow_members", form.fields)
        self.assertNotIn("allow_staff", form.fields)

    def test_editing_legacy_employee_position_preserves_legacy_flags(self):
        position = OrganizationalPosition.objects.create(
            association=self.association,
            code="legacy_employee_role",
            title="سمت قدیمی کارمندی",
            allow_members=False,
            allow_staff=True,
        )
        form = OrganizationalPositionAdminForm(data={
            "association": str(self.association.pk),
            "title": position.title,
            "scope": position.scope,
            "unit_type": position.unit_type,
            "max_active_holders": "",
            "eligible_member_types": [],
            "is_active": "on",
        }, instance=position)
        self.assertTrue(form.is_valid(), form.errors)
        updated = form.save()
        self.assertFalse(updated.allow_members)
        self.assertTrue(updated.allow_staff)
