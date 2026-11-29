
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from .models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)


User = get_user_model()


class ActiveUnitManagerConstraintTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()

        self.association = Association.objects.create(
            name="کانون آزمایشی",
            code="MANAGER-TEST",
        )

        self.unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )

        self.user1 = User.objects.create_user(
            username="unit_manager_1",
            password="test-password",
        )

        self.user2 = User.objects.create_user(
            username="unit_manager_2",
            password="test-password",
        )

        self.membership1 = StaffMembership.objects.create(
            user=self.user1,
            association=self.association,
            employee_number="M-001",
            joined_at=self.today,
        )

        self.membership2 = StaffMembership.objects.create(
            user=self.user2,
            association=self.association,
            employee_number="M-002",
            joined_at=self.today,
        )

        self.manager_assignment = UnitAssignment.objects.create(
            membership=self.membership1,
            unit=self.unit,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_primary=True,
            is_active=True,
            started_at=self.today,
        )

    def test_second_active_manager_for_same_unit_is_rejected(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                UnitAssignment.objects.create(
                    membership=self.membership2,
                    unit=self.unit,
                    role=UnitAssignment.Role.UNIT_MANAGER,
                    is_primary=True,
                    is_active=True,
                    started_at=self.today,
                )

        self.assertEqual(
            UnitAssignment.objects.filter(
                unit=self.unit,
                role=UnitAssignment.Role.UNIT_MANAGER,
                is_active=True,
            ).count(),
            1,
        )

    def test_regular_staff_can_coexist_with_unit_manager(self):
        staff_assignment = UnitAssignment.objects.create(
            membership=self.membership2,
            unit=self.unit,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
            started_at=self.today,
        )

        self.assertTrue(staff_assignment.is_active)

        self.assertEqual(
            UnitAssignment.objects.filter(
                unit=self.unit,
                role=UnitAssignment.Role.UNIT_MANAGER,
                is_active=True,
            ).count(),
            1,
        )

    def test_new_manager_can_be_assigned_after_previous_manager_ends(self):
        self.manager_assignment.is_active = False
        self.manager_assignment.ended_at = self.today
        self.manager_assignment.save(
            update_fields=("is_active", "ended_at")
        )

        new_assignment = UnitAssignment.objects.create(
            membership=self.membership2,
            unit=self.unit,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_primary=True,
            is_active=True,
            started_at=self.today,
        )

        self.assertTrue(new_assignment.is_active)

        self.assertEqual(
            UnitAssignment.objects.filter(
                unit=self.unit,
                role=UnitAssignment.Role.UNIT_MANAGER,
                is_active=True,
            ).count(),
            1,
        )
