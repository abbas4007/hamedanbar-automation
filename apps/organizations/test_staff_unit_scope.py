from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.accounts.staff_organization_forms import UnitAssignmentManagementForm, PrimaryAssignmentTransferForm
from apps.organizations.employee_admin import EmployeeManagementForm
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from apps.organizations.services import assign_staff_to_unit, appoint_unit_manager, end_unit_assignment

User = get_user_model()


class StaffUnitScopeTests(TestCase):
    # HMB_EMPLOYEE_ONBOARDING_SIMPLIFICATION_V1
    @classmethod
    def setUpTestData(cls):
        cls.association = Association.objects.create(name="کانون همدان", code="ham", is_active=True)
        cls.board = OrganizationalUnit.objects.create(association=cls.association, name="هیئت‌مدیره", code="board", unit_type=OrganizationalUnit.UnitType.BOARD)
        cls.commission = OrganizationalUnit.objects.create(association=cls.association, name="کمیسیون", code="commission", unit_type=OrganizationalUnit.UnitType.COMMISSION)
        cls.board_child = OrganizationalUnit.objects.create(association=cls.association, name="دبیرخانه هیئت‌مدیره", code="board-child", unit_type=OrganizationalUnit.UnitType.DEPARTMENT, parent=cls.board)
        cls.commission_child = OrganizationalUnit.objects.create(association=cls.association, name="دبیر کمیسیون", code="commission-child", unit_type=OrganizationalUnit.UnitType.DEPARTMENT, parent=cls.commission)
        cls.secretariat = OrganizationalUnit.objects.create(association=cls.association, name="دبیرخانه", code="secretariat", unit_type=OrganizationalUnit.UnitType.SECRETARIAT)
        cls.department = OrganizationalUnit.objects.create(association=cls.association, name="اداره اجرایی", code="department", unit_type=OrganizationalUnit.UnitType.DEPARTMENT)
        group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        cls.user = User.objects.create_user(username="staff-scope-test", password="test-password")
        cls.user.groups.add(group)
        cls.membership = StaffMembership.objects.create(user=cls.user, association=cls.association, employee_number="SCOPE-1", joined_at=timezone.localdate(), status=StaffMembership.Status.ACTIVE)

    def test_onboarding_exposes_only_primary_unit_and_hides_secondary_assignment_fields(self):
        form = EmployeeManagementForm(initial={"association": self.association.pk})
        self.assertIn("primary_unit", form.fields)
        self.assertNotIn("additional_units", form.fields)
        self.assertNotIn("manager_units", form.fields)
        self.assertNotIn("existing_membership", form.fields)
        ids = set(form.fields["primary_unit"].queryset.values_list("pk", flat=True))
        self.assertEqual(ids, {self.secretariat.pk, self.department.pk})
        operation_values = {value for value, _label in form.fields["operation"].choices}
        self.assertEqual(operation_values, {"new_account", "existing_account"})

    def test_detail_page_add_assignment_form_locks_employee_and_only_adds_secondary_units(self):
        form = UnitAssignmentManagementForm(membership=self.membership)
        self.assertTrue(form.fields["membership"].disabled)
        self.assertEqual(list(form.fields["membership"].queryset.values_list("pk", flat=True)), [self.membership.pk])
        self.assertNotIn("is_primary", form.fields)
        unit_ids = set(form.fields["unit"].queryset.values_list("pk", flat=True))
        self.assertEqual(unit_ids, {self.secretariat.pk, self.department.pk})

    def test_secondary_employee_unit_forms_apply_same_scope(self):
        form = UnitAssignmentManagementForm()
        ids = set(form.fields["unit"].queryset.values_list("pk", flat=True))
        self.assertEqual(ids, {self.secretariat.pk, self.department.pk})
        transfer = PrimaryAssignmentTransferForm(membership=self.membership)
        transfer_ids = set(transfer.fields["unit"].queryset.values_list("pk", flat=True))
        self.assertEqual(transfer_ids, {self.secretariat.pk, self.department.pk})

    def test_staff_assignment_service_rejects_board_commission_and_descendants(self):
        for unit in (self.board, self.commission, self.board_child, self.commission_child):
            with self.subTest(unit=unit.code):
                with self.assertRaises(ValidationError):
                    assign_staff_to_unit(membership_id=self.membership.pk, unit_id=unit.pk, is_primary=False)

    def test_unit_manager_service_rejects_board_commission_and_descendants(self):
        for unit in (self.board, self.commission, self.board_child, self.commission_child):
            with self.subTest(unit=unit.code):
                with self.assertRaises(ValidationError):
                    appoint_unit_manager(membership_id=self.membership.pk, unit_id=unit.pk)

    def test_allowed_secretariat_and_department_remain_assignable(self):
        assignment = assign_staff_to_unit(membership_id=self.membership.pk, unit_id=self.secretariat.pk, is_primary=True)
        self.assertEqual(assignment.unit_id, self.secretariat.pk)

    def test_legacy_assignment_in_restricted_unit_can_still_be_ended(self):
        legacy = UnitAssignment.objects.create(membership=self.membership, unit=self.board, title="مسئولیت تاریخی", role=UnitAssignment.Role.STAFF, is_primary=True, is_active=True, started_at=self.membership.joined_at)
        ended = end_unit_assignment(assignment_id=legacy.pk, ended_at=timezone.localdate())
        self.assertFalse(ended.is_active)
        self.assertIsNotNone(ended.ended_at)

    def test_new_model_validation_rejects_restricted_unit(self):
        assignment = UnitAssignment(membership=self.membership, unit=self.commission, role=UnitAssignment.Role.STAFF, is_primary=True, started_at=self.membership.joined_at)
        with self.assertRaises(ValidationError):
            assignment.full_clean()
