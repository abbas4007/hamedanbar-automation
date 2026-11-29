from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

from .models import Delivery, Letter
from io import BytesIO
from openpyxl import load_workbook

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
            name=EMPLOYEES_GROUP_NAME
        )
        self.managers_group, _ = Group.objects.get_or_create(
            name=MANAGERS_GROUP_NAME
        )

        self.unit_manager = self._create_staff(
            "report_unit_manager",
            self.association,
            self.secretariat,
            role=UnitAssignment.Role.UNIT_MANAGER,
        )
        self.other_unit_employee = self._create_staff(
            "report_other_employee",
            self.association,
            self.prosecutor,
            role=UnitAssignment.Role.STAFF,
        )
        self.global_manager = User.objects.create_user(
            username="report_global_manager",
            password="test-password",
        )
        self.global_manager.groups.add(self.managers_group)
        StaffMembership.objects.create(
            user=self.global_manager,
            association=self.association,
            employee_number="REPORT-GLOBAL-001",
            status=StaffMembership.Status.ACTIVE,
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
            actor=self.global_manager,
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

    def test_unit_manager_sees_only_units_under_own_responsibility(self):
        self.client.force_login(self.unit_manager)
        response = self.client.get(reverse("secretariat:management_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "دبیرخانه گزارش")
        self.assertNotContains(response, "دادسرای گزارش")
        self.assertNotContains(response, "واحد کانون دیگر")

    def test_global_manager_sees_units_only_in_active_associations(self):
        self.client.force_login(self.global_manager)
        response = self.client.get(reverse("secretariat:management_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "دبیرخانه گزارش")
        self.assertContains(response, "دادسرای گزارش")
        self.assertNotContains(response, "واحد کانون دیگر")

    def test_regular_employee_cannot_open_management_dashboard(self) :
        self.other_unit_employee.groups.clear()
        self.other_unit_employee.groups.add(self.employees_group)

        self.client.force_login(self.other_unit_employee)

        response = self.client.get(
            reverse("secretariat:management_dashboard")
        )

        self.assertEqual(response.status_code, 403)
    def test_report_never_renders_letter_subject_or_body(self):
        self.client.force_login(self.unit_manager)
        response = self.client.get(reverse("secretariat:management_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "SECRET SUBJECT SHOULD NOT APPEAR 12587")
        self.assertNotContains(response, "متن خصوصی SECRET SUBJECT")
        self.assertNotContains(response, "مرجع آزمایشی محرمانه")

    def test_unit_status_metrics_are_scoped_without_deadline_metrics(self):
        self.client.force_login(self.unit_manager)
        response = self.client.get(reverse("secretariat:management_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["unit_count"], 1)
        self.assertEqual(response.context["total_count"], 1)
        self.assertEqual(response.context["pending_count"], 1)
        self.assertEqual(response.context["completed_count"], 0)
        self.assertNotIn("overdue_count", response.context)
        self.assertNotIn("overdue_deliveries", response.context)
    def test_unit_manager_excel_export_is_scope_limited(self):
        self.client.force_login(self.unit_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "spreadsheetml",
            response["Content-Type"],
        )

        workbook = load_workbook(BytesIO(response.content), data_only=True)

        unit_rows = list(
            workbook["عملکرد واحدها"].iter_rows(values_only=True)
        )

        unit_names = {
            row[0]
            for row in unit_rows[3:]
            if row[0]
        }

        self.assertIn(self.secretariat.name, unit_names)
        self.assertNotIn(self.prosecutor.name, unit_names)
        self.assertNotIn(self.other_unit.name, unit_names)

        self.assertNotIn("درخواست‌های آنلاین", workbook.sheetnames)

        all_values = [
            value
            for sheet in workbook.worksheets
            for row in sheet.iter_rows(values_only=True)
            for value in row
        ]

        self.assertNotIn(
            "SECRET SUBJECT SHOULD NOT APPEAR 12587",
            all_values,
        )

        workbook.close()

    def test_global_manager_excel_export_respects_association_scope(self):
        self.client.force_login(self.global_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 200)

        workbook = load_workbook(BytesIO(response.content), data_only=True)

        self.assertIn("درخواست‌های آنلاین", workbook.sheetnames)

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

    def test_excel_export_respects_jalali_date_filter(self):
        self.client.force_login(self.unit_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export"),
            {
                "start_date": "1390/01/01 09:00:00",
                "end_date": "1390/01/02 09:00:00",
            },
        )

        self.assertEqual(response.status_code, 200)

        workbook = load_workbook(BytesIO(response.content), data_only=True)

        summary_rows = list(
            workbook["خلاصه مدیریتی"].iter_rows(
                min_row=6,
                values_only=True,
            )
        )

        total_row = next(
            row for row in summary_rows
            if row[0] == "کل ابلاغ‌ها"
        )

        self.assertEqual(total_row[1], 0)

        workbook.close()

    def test_excel_export_rejects_invalid_date(self):
        self.client.force_login(self.unit_manager)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export"),
            {
                "start_date": "1405/99/99",
                "end_date": "1405/09/03",
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_regular_employee_cannot_export_management_report(self):
        self.client.force_login(self.other_unit_employee)

        response = self.client.get(
            reverse("secretariat:management_dashboard_export")
        )

        self.assertEqual(response.status_code, 403)