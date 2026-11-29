
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from .models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from .services import appoint_unit_manager


User = get_user_model()


class AppointUnitManagerTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()

        self.association = Association.objects.create(
            name="کانون آزمایشی",
            code="MANAGER-SERVICE",
        )

        self.unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )

        self.old_user = User.objects.create_user(
            username="previous_manager",
            password="test-password",
        )

        self.new_user = User.objects.create_user(
            username="new_manager",
            password="test-password",
        )

        self.old_membership = StaffMembership.objects.create(
            user=self.old_user,
            association=self.association,
            employee_number="OLD-001",
            joined_at=self.today - timedelta(days=30),
        )

        self.new_membership = StaffMembership.objects.create(
            user=self.new_user,
            association=self.association,
            employee_number="NEW-001",
            joined_at=self.today - timedelta(days=30),
        )

        self.old_assignment = UnitAssignment.objects.create(
            membership=self.old_membership,
            unit=self.unit,
            role=UnitAssignment.Role.UNIT_MANAGER,
            title="مسئول قبلی",
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=10),
        )

        self.staff_assignment = UnitAssignment.objects.create(
            membership=self.new_membership,
            unit=self.unit,
            role=UnitAssignment.Role.STAFF,
            title="کارمند دبیرخانه",
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=5),
        )

    def test_appoint_new_manager_preserves_previous_history(self):
        new_manager = appoint_unit_manager(
            membership_id=self.new_membership.pk,
            unit_id=self.unit.pk,
            title="مسئول جدید دبیرخانه",
            effective_date=self.today,
        )

        self.old_assignment.refresh_from_db()
        self.staff_assignment.refresh_from_db()

        self.assertFalse(self.old_assignment.is_active)
        self.assertEqual(self.old_assignment.ended_at, self.today)
        self.assertEqual(
            self.old_assignment.role,
            UnitAssignment.Role.UNIT_MANAGER,
        )

        self.assertFalse(self.staff_assignment.is_active)
        self.assertEqual(self.staff_assignment.ended_at, self.today)

        self.assertEqual(
            new_manager.role,
            UnitAssignment.Role.UNIT_MANAGER,
        )
        self.assertTrue(new_manager.is_active)
        self.assertEqual(new_manager.membership_id, self.new_membership.pk)
        self.assertEqual(new_manager.title, "مسئول جدید دبیرخانه")

        # Previous manager remains an active regular employee.
        former_manager_staff = UnitAssignment.objects.get(
            membership=self.old_membership,
            unit=self.unit,
            is_active=True,
        )
        self.assertEqual(
            former_manager_staff.role,
            UnitAssignment.Role.STAFF,
        )

        self.assertEqual(
            UnitAssignment.objects.filter(
                unit=self.unit,
                role=UnitAssignment.Role.UNIT_MANAGER,
                is_active=True,
            ).count(),
            1,
        )

    def test_appoint_existing_manager_is_idempotent(self):
        result = appoint_unit_manager(
            membership_id=self.old_membership.pk,
            unit_id=self.unit.pk,
        )

        self.assertEqual(result.pk, self.old_assignment.pk)

        self.assertEqual(
            UnitAssignment.objects.filter(
                unit=self.unit,
                role=UnitAssignment.Role.UNIT_MANAGER,
                is_active=True,
            ).count(),
            1,
        )

    def test_new_member_without_unit_assignment_can_become_manager(self):
        third_user = User.objects.create_user(
            username="third_manager",
            password="test-password",
        )

        third_membership = StaffMembership.objects.create(
            user=third_user,
            association=self.association,
            employee_number="THIRD-001",
            joined_at=self.today - timedelta(days=10),
        )

        result = appoint_unit_manager(
            membership_id=third_membership.pk,
            unit_id=self.unit.pk,
        )

        self.assertEqual(
            result.role,
            UnitAssignment.Role.UNIT_MANAGER,
        )
        self.assertTrue(result.is_active)

    def test_member_from_another_association_cannot_become_manager(self):
        other_association = Association.objects.create(
            name="کانون دیگر",
            code="OTHER-MANAGER",
        )

        other_user = User.objects.create_user(
            username="other_manager",
            password="test-password",
        )

        other_membership = StaffMembership.objects.create(
            user=other_user,
            association=other_association,
            employee_number="OTHER-001",
        )

        with self.assertRaises(ValidationError):
            appoint_unit_manager(
                membership_id=other_membership.pk,
                unit_id=self.unit.pk,
            )