from apps.members.models import MemberProfile

from apps.organizations.appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from openpyxl import load_workbook

from apps.accounts.managers import (
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)
from apps.organizations.leadership_models import (
    AssociationLeadershipAssignment,
)
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.secretariat.templatetags.secretariat_tags import (
    can_access_management_dashboard,
)

from .models import Delivery, Letter

User = get_user_model()


class ManagementDashboardAccessTests(TestCase):

    def setUp(self):
        self.association = Association.objects.create(
            name="کانون گزارش آزمایشی",
            code="REPORT-HAM",
        )
        self.other_association = Association.objects.create(
            name="کانون خارج از دامنه",
            code="REPORT-OTHER",
        )

        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه گزارش",
            code="report-secretariat",
        )
        self.prosecutor = OrganizationalUnit.objects.create(
            association=self.association,
            name="دادسرای گزارش",
            code="report-prosecutor",
        )
        self.other_unit = OrganizationalUnit.objects.create(
            association=self.other_association,
            name="واحد کانون دیگر",
            code="outside-unit",
        )

        self.employees_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME,
        )
        self.managers_group, _ = Group.objects.get_or_create(
            name=MANAGERS_GROUP_NAME,
        )

        # Unit manager: has UNIT_MANAGER assignment but no association-wide role.
        self.unit_manager = self._create_staff(
            "report_unit_manager",
            self.association,
            self.secretariat,
            role=UnitAssignment.Role.UNIT_MANAGER,
        )

        # Regular employee.
        self.other_unit_employee = self._create_staff(
            "report_other_employee",
            self.association,
            self.prosecutor,
            role=UnitAssignment.Role.STAFF,
        )

        # Manager group alone must not grant report access.
        self.manager_without_leadership = User.objects.create_user(
            username="report_manager_without_leadership",
            password="test-password",
        )
        self.manager_without_leadership.groups.add(self.managers_group)

        StaffMembership.objects.create(
            user=self.manager_without_leadership,
            association=self.association,
            employee_number="REPORT-MANAGER-NO-ROLE",
            status=StaffMembership.Status.ACTIVE,
        )

        # Association President.
        self.president = self._create_president("report_president")

        # Association Internal Manager.
        self.internal_manager = self._create_leader(
            "report_internal_manager",
            AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            "REPORT-INTERNAL-001",
        )

        # Global superuser.
        self.superuser = User.objects.create_user(
            username="report_superuser",
            password="test-password",
        )
        self.superuser.is_staff = True
        self.superuser.is_superuser = True
        self.superuser.save(
            update_fields=("is_staff", "is_superuser")
        )

        self._create_delivery(
            unit=self.secretariat,
            actor=self.unit_manager,
            subject="SECRET SUBJECT SHOULD NOT APPEAR 12587",
            status=Delivery.Status.PENDING,
        )
        self._create_delivery(
            unit=self.prosecutor,
            actor=self.other_unit_employee,
            subject="OTHER UNIT SUBJECT 78321",
            status=Delivery.Status.COMPLETED,
        )
        self._create_delivery(
            unit=self.other_unit,
            actor=self.superuser,
            subject="OUTSIDE ASSOCIATION SUBJECT 98341",
            status=Delivery.Status.PENDING,
        )

    def _create_staff(self, username, association, unit, role):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )
        user.groups.add(self.employees_group)

        membership = StaffMembership.objects.create(
            user=user,
            association=association,
            employee_number=f"REPORT-{username}",
            status=StaffMembership.Status.ACTIVE,
        )

        UnitAssignment.objects.create(
            membership=membership,
            unit=unit,
            role=role,
            is_primary=True,
            is_active=True,
        )

        return user
    def _create_president(self, username):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )

        profile = MemberProfile.objects.create(
            user=user,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )

        membership = MemberAssociationMembership.objects.create(
            member_profile=profile,
            association=self.association,
        )

        position = OrganizationalPosition.objects.create(
            association=self.association,
            code="president",
            title="رئیس کانون",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=1,
            allow_members=True,
            eligible_member_types=[
                MemberProfile.MemberType.LAWYER
            ],
            allow_staff=False,
        )

        OrganizationalAppointment.objects.create(
            association=self.association,
            position=position,
            member_association_membership=membership,
        )

        return user

    def _create_leader(self, username, leadership_role, employee_number):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )
        user.groups.add(self.managers_group)

        membership = StaffMembership.objects.create(
            user=user,
            association=self.association,
            employee_number=employee_number,
            status=StaffMembership.Status.ACTIVE,
        )

        AssociationLeadershipAssignment.objects.create(
            association=self.association,
            membership=membership,
            role=leadership_role,
        )

        return user

    def _create_delivery(self, *, unit, actor, subject, status):
        letter = Letter.objects.create(
            association=unit.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.DRAFT,
            subject=subject,
            body=f"متن خصوصی {subject}",
            sender_name="مرجع آزمایشی محرمانه",
            created_by=actor,
            confidentiality=Letter.Confidentiality.CONFIDENTIAL,
        )

        return Delivery.objects.create(
            letter=letter,
            recipient_unit=unit,
            assigned_by=actor,
            status=status,
        )

    # ---------------------------------------------------------
    # Dashboard access
    # ---------------------------------------------------------

    def test_president_sees_only_units_of_own_association(self):
        self.client.force_login(self.president)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.secretariat.name)
        self.assertContains(response, self.prosecutor.name)
        self.assertNotContains(response, self.other_unit.name)

    def test_internal_manager_sees_only_units_of_own_association(self):
        self.client.force_login(self.internal_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.secretariat.name)
        self.assertContains(response, self.prosecutor.name)
        self.assertNotContains(response, self.other_unit.name)

    def test_superuser_sees_all_active_associations(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.secretariat.name)
        self.assertContains(response, self.prosecutor.name)
        self.assertContains(response, self.other_unit.name)

    def test_unit_manager_cannot_open_management_dashboard(self):
        self.client.force_login(self.unit_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 403)

    def test_regular_employee_cannot_open_management_dashboard(self):
        self.client.force_login(self.other_unit_employee)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 403)

    def test_managers_group_without_leadership_cannot_open_dashboard(self):
        self.client.force_login(self.manager_without_leadership)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 403)

    # ---------------------------------------------------------
    # Sidebar menu access
    # ---------------------------------------------------------

    def test_management_dashboard_menu_matches_authorized_roles(self):
        self.assertTrue(
            can_access_management_dashboard(self.president)
        )
        self.assertTrue(
            can_access_management_dashboard(self.internal_manager)
        )
        self.assertTrue(
            can_access_management_dashboard(self.superuser)
        )

        self.assertFalse(
            can_access_management_dashboard(self.unit_manager)
        )
        self.assertFalse(
            can_access_management_dashboard(self.other_unit_employee)
        )
        self.assertFalse(
            can_access_management_dashboard(
                self.manager_without_leadership
            )
        )

    # ---------------------------------------------------------
    # Dashboard data protection
    # ---------------------------------------------------------

    def test_report_never_renders_letter_subject_or_body(self):
        self.client.force_login(self.president)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(
            response,
            "SECRET SUBJECT SHOULD NOT APPEAR 12587",
        )
        self.assertNotContains(
            response,
            "متن خصوصی SECRET SUBJECT",
        )
        self.assertNotContains(
            response,
            "مرجع آزمایشی محرمانه",
        )

    def test_president_metrics_cover_all_units_of_own_association(self):
        self.client.force_login(self.president)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["unit_count"], 2)
        self.assertEqual(response.context["total_count"], 2)
        self.assertEqual(response.context["pending_count"], 1)
        self.assertEqual(response.context["completed_count"], 1)

        self.assertNotIn("overdue_count", response.context)
        self.assertNotIn("overdue_deliveries", response.context)

    # ---------------------------------------------------------
    # Excel export access and scope
    # ---------------------------------------------------------

    def test_president_excel_export_respects_association_scope(self):
        self.client.force_login(self.president)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "spreadsheetml",
            response["Content-Type"],
        )

        workbook = load_workbook(
            BytesIO(response.content),
            data_only=True,
        )

        self.assertIn(
            "درخواست‌های آنلاین",
            workbook.sheetnames,
        )

        unit_rows = list(
            workbook["عملکرد واحدها"].iter_rows(values_only=True)
        )

        unit_names = {
            row[0]
            for row in unit_rows[3:]
            if row[0]
        }

        self.assertIn(self.secretariat.name, unit_names)
        self.assertIn(self.prosecutor.name, unit_names)
        self.assertNotIn(self.other_unit.name, unit_names)

        workbook.close()

    def test_internal_manager_excel_export_respects_association_scope(self):
        self.client.force_login(self.internal_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 200)

        workbook = load_workbook(
            BytesIO(response.content),
            data_only=True,
        )

        unit_rows = list(
            workbook["عملکرد واحدها"].iter_rows(values_only=True)
        )

        unit_names = {
            row[0]
            for row in unit_rows[3:]
            if row[0]
        }

        self.assertIn(self.secretariat.name, unit_names)
        self.assertIn(self.prosecutor.name, unit_names)
        self.assertNotIn(self.other_unit.name, unit_names)

        workbook.close()

    def test_superuser_excel_export_sees_all_active_associations(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 200)

        workbook = load_workbook(
            BytesIO(response.content),
            data_only=True,
        )

        unit_rows = list(
            workbook["عملکرد واحدها"].iter_rows(values_only=True)
        )

        unit_names = {
            row[0]
            for row in unit_rows[3:]
            if row[0]
        }

        self.assertIn(self.secretariat.name, unit_names)
        self.assertIn(self.prosecutor.name, unit_names)
        self.assertIn(self.other_unit.name, unit_names)

        workbook.close()

    def test_unit_manager_cannot_export_management_report(self):
        self.client.force_login(self.unit_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 403)

    def test_regular_employee_cannot_export_management_report(self):
        self.client.force_login(self.other_unit_employee)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 403)

    def test_manager_without_leadership_cannot_export_report(self):
        self.client.force_login(self.manager_without_leadership)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 403)

    # ---------------------------------------------------------
    # Date filtering
    # ---------------------------------------------------------

    def test_excel_export_respects_jalali_date_filter(self):
        self.client.force_login(self.president)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export"),
            {
                "start_date": "1390/01/01 09:00:00",
                "end_date": "1390/01/02 09:00:00",
            },
        )

        self.assertEqual(response.status_code, 200)

        workbook = load_workbook(
            BytesIO(response.content),
            data_only=True,
        )

        summary_rows = list(
            workbook["خلاصه مدیریتی"].iter_rows(
                min_row=6,
                values_only=True,
            )
        )

        total_row = next(
            row
            for row in summary_rows
            if row[0] == "کل ابلاغ‌ها"
        )

        self.assertEqual(total_row[1], 0)

        workbook.close()

    def test_excel_export_rejects_invalid_date(self):
        self.client.force_login(self.president)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export"),
            {
                "start_date": "1405/99/99",
                "end_date": "1405/09/03",
            },
        )

        self.assertEqual(response.status_code, 400)
