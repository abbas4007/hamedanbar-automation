from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

User = get_user_model()


class StaffMenuAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.association = Association.objects.create(
            name="کانون آزمون دسترسی منو",
            code="MENU-ACCESS-TEST",
        )
        cls.secretariat = OrganizationalUnit.objects.create(
            association=cls.association,
            name="دبیرخانه",
            code="secretariat",
        )
        cls.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )
        cls.manager_group, _ = Group.objects.get_or_create(
            name=MANAGERS_GROUP_NAME
        )

        cls.internal_manager = User.objects.create_user(
            username="menu-internal-manager",
            password="test-password",
        )
        cls.internal_manager.groups.add(cls.manager_group)
        cls.internal_manager_membership = StaffMembership.objects.create(
            user=cls.internal_manager,
            association=cls.association,
            status=StaffMembership.Status.ACTIVE,
        )
        AssociationLeadershipAssignment.objects.create(
            association=cls.association,
            membership=cls.internal_manager_membership,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        cls.secretariat_staff = User.objects.create_user(
            username="menu-secretariat-staff",
            password="test-password",
        )
        cls.secretariat_staff.groups.add(cls.employee_group)
        cls.secretariat_membership = StaffMembership.objects.create(
            user=cls.secretariat_staff,
            association=cls.association,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=cls.secretariat_membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

    def assert_lawyer_request_views_denied(self):
        for route_name in (
            "online_request_list",
            "online_request_dashboard",
            "online_request_export",
            "online_request_notifications",
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(reverse(f"secretariat:{route_name}"))
                self.assertEqual(response.status_code, 403)
    def assert_lawyer_request_views_readable(self):
        for route_name in (
            "online_request_list",
            "online_request_dashboard",
            "online_request_export",
            "online_request_notifications",
        ):
            with self.subTest(route_name=route_name):
                response = self.client.get(
                    reverse(f"secretariat:{route_name}")
                )
                self.assertEqual(
                    response.status_code,
                    200,
                    f"{route_name} should be readable by association leadership.",
                )

    def test_internal_manager_sees_workflow_and_lawyer_request_menus_but_not_unit_menus(self):
        self.client.force_login(self.internal_manager)
        response = self.client.get(reverse("secretariat:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "میز کار")
        self.assertContains(response, "وظایف گردش کار")
        self.assertContains(response, "کارتابل مکاتبات")
        self.assertNotContains(response, "دفتر نامه‌های وارده")
        self.assertNotContains(response, "دفتر نامه‌های صادره")
        self.assertNotContains(response, "درخواست‌های وکلا")
        self.assertContains(response, "اعلان‌های دبیرخانه")
        self.assertEqual(
            self.client.get(reverse("secretariat:inbox")).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("secretariat:workflow_my_tasks")).status_code,
            200,
        )

        self.assert_lawyer_request_views_readable()

    def test_internal_manager_can_view_requests_even_if_secretariat_unit_assignment_exists(self):
        UnitAssignment.objects.create(
            membership=self.internal_manager_membership,
            unit=self.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(self.internal_manager)

        dashboard = self.client.get(reverse("secretariat:dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "کارتابل مکاتبات")
        self.assertNotContains(dashboard, "درخواست‌های وکلا")
        self.assertContains(dashboard, "اعلان‌های دبیرخانه")
        self.assertEqual(
            self.client.get(reverse("secretariat:inbox")).status_code,
            200,
        )
        self.assert_lawyer_request_views_readable()

    def test_secretariat_staff_sees_and_can_open_lawyer_request_menu(self):
        self.client.force_login(self.secretariat_staff)
        dashboard = self.client.get(reverse("secretariat:dashboard"))

        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "کارتابل مکاتبات")
        self.assertContains(dashboard, "دفتر نامه‌های وارده")
        self.assertContains(dashboard, "دفتر نامه‌های صادره")
        self.assertNotContains(dashboard, "درخواست‌های وکلا")
        self.assertContains(dashboard, "اعلان‌های دبیرخانه")
        self.assertEqual(
            self.client.get(reverse("secretariat:online_request_list")).status_code,
            200,
        )
