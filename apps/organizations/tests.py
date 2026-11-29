from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME

from .models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .services import (
    assign_staff_to_unit,
    create_organizational_unit,
    create_staff_membership,
    deactivate_organizational_unit,
    deactivate_staff_membership,
    end_unit_assignment,
    transfer_primary_assignment,
)

User = get_user_model()


class OrganizationModelTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.association = Association.objects.create(
            name="کانون وکلای همدان",
            code="HAM-MODEL",
        )
        self.other_association = Association.objects.create(
            name="کانون آزمایشی",
            code="TEST-MODEL",
        )
        self.user = User.objects.create_user(
            username="model_employee",
            password="test-password",
        )
        employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.user.groups.add(employee_group)
        self.unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="SECRETARIAT-MODEL",
        )
        self.membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=self.today - timedelta(days=30),
        )

    def test_association_string(self):
        self.assertEqual(str(self.association), "کانون وکلای همدان")

    def test_unit_cannot_be_its_own_parent(self):
        self.unit.parent = self.unit
        with self.assertRaises(ValidationError):
            self.unit.full_clean()

    def test_unit_cannot_have_parent_from_another_association(self):
        other_unit = OrganizationalUnit.objects.create(
            association=self.other_association,
            name="واحد دیگر",
            code="OTHER-PARENT",
        )
        unit = OrganizationalUnit(
            association=self.association,
            name="واحد فرزند",
            code="CHILD-PARENT",
            parent=other_unit,
        )
        with self.assertRaises(ValidationError):
            unit.full_clean()

    def test_membership_end_date_cannot_precede_join_date(self):
        self.membership.ended_at = self.membership.joined_at - timedelta(days=1)
        with self.assertRaises(ValidationError):
            self.membership.full_clean()

    def test_active_membership_cannot_have_end_date(self):
        self.membership.ended_at = self.today
        with self.assertRaises(ValidationError):
            self.membership.full_clean()

    def test_inactive_membership_requires_end_date(self):
        self.membership.status = StaffMembership.Status.INACTIVE
        with self.assertRaises(ValidationError):
            self.membership.full_clean()

    def test_employee_can_have_active_primary_assignment(self):
        assignment = UnitAssignment(
            membership=self.membership,
            unit=self.unit,
            is_primary=True,
            is_active=True,
        )
        assignment.full_clean()
        assignment.save()
        self.assertEqual(
            UnitAssignment.objects.filter(
                membership=self.membership,
                is_active=True,
                is_primary=True,
            ).count(),
            1,
        )

    def test_assignment_end_date_cannot_precede_start_date(self):
        assignment = UnitAssignment(
            membership=self.membership,
            unit=self.unit,
            started_at=self.today,
            ended_at=self.today - timedelta(days=1),
        )
        with self.assertRaises(ValidationError):
            assignment.full_clean()

    def test_active_assignment_rejects_inactive_membership(self):
        self.membership.status = StaffMembership.Status.INACTIVE
        self.membership.ended_at = self.today
        self.membership.save(update_fields=("status", "ended_at"))

        assignment = UnitAssignment(
            membership=self.membership,
            unit=self.unit,
            started_at=self.today - timedelta(days=1),
        )
        with self.assertRaises(ValidationError):
            assignment.full_clean()

    def test_active_assignment_rejects_inactive_unit(self):
        self.unit.is_active = False
        self.unit.save(update_fields=("is_active",))

        assignment = UnitAssignment(
            membership=self.membership,
            unit=self.unit,
        )
        with self.assertRaises(ValidationError):
            assignment.full_clean()

    def test_inactive_assignment_requires_end_date(self):
        assignment = UnitAssignment(
            membership=self.membership,
            unit=self.unit,
            is_active=False,
        )
        with self.assertRaises(ValidationError):
            assignment.full_clean()


class OrganizationServiceTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.association = Association.objects.create(
            name="کانون وکلای همدان",
            code="HAM-SERVICE",
        )
        self.other_association = Association.objects.create(
            name="کانون آزمایشی",
            code="TEST-SERVICE",
        )
        self.user = User.objects.create_user(
            username="service_employee",
            password="test-password",
        )
        employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.user.groups.add(employee_group)

        self.unit1 = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="SECRETARIAT-SERVICE",
        )
        self.unit2 = OrganizationalUnit.objects.create(
            association=self.association,
            name="دادسرا",
            code="PROSECUTOR-SERVICE",
        )
        self.membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=self.today - timedelta(days=30),
        )

    def test_create_staff_membership(self):
        user = User.objects.create_user(
            username="new_employee",
            password="test-password",
        )
        employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        user.groups.add(employee_group)

        membership = create_staff_membership(
            user_id=user.pk,
            association_id=self.association.pk,
            employee_number="1001",
        )

        self.assertEqual(membership.user_id, user.pk)
        self.assertEqual(membership.association_id, self.association.pk)
        self.assertEqual(membership.status, StaffMembership.Status.ACTIVE)

    def test_create_membership_rejects_non_staff_user(self):
        user = User.objects.create_user(
            username="ordinary_user",
            password="test-password",
        )
        with self.assertRaises(ValidationError):
            create_staff_membership(
                user_id=user.pk,
                association_id=self.association.pk,
            )

    def test_create_membership_rejects_inactive_association(self):
        self.association.is_active = False
        self.association.save(update_fields=("is_active",))

        user = User.objects.create_user(
            username="inactive_association_user",
            password="test-password",
        )
        user.groups.add(Group.objects.get(name=EMPLOYEES_GROUP_NAME))

        with self.assertRaises(ValidationError):
            create_staff_membership(
                user_id=user.pk,
                association_id=self.association.pk,
            )

    def test_create_organizational_unit(self):
        child = create_organizational_unit(
            association_id=self.association.pk,
            name="دبیرخانه فرعی",
            code="SECRETARIAT-CHILD",
            parent_id=self.unit1.pk,
        )
        self.assertEqual(child.parent_id, self.unit1.pk)
        self.assertEqual(child.association_id, self.association.pk)

    def test_create_unit_rejects_parent_from_another_association(self):
        other_unit = OrganizationalUnit.objects.create(
            association=self.other_association,
            name="واحد دیگر",
            code="OTHER-SERVICE",
        )
        with self.assertRaises(ValidationError):
            create_organizational_unit(
                association_id=self.association.pk,
                name="واحد نامعتبر",
                code="INVALID-CHILD",
                parent_id=other_unit.pk,
            )

    def test_assign_staff_to_unit(self):
        assignment = assign_staff_to_unit(
            membership_id=self.membership.pk,
            unit_id=self.unit1.pk,
            title="مسئول دبیرخانه",
        )
        self.assertTrue(assignment.is_active)
        self.assertTrue(assignment.is_primary)
        self.assertEqual(assignment.unit_id, self.unit1.pk)

    def test_assignment_rejects_inactive_membership(self):
        self.membership.status = StaffMembership.Status.INACTIVE
        self.membership.ended_at = self.today
        self.membership.save(update_fields=("status", "ended_at"))

        with self.assertRaises(ValidationError):
            assign_staff_to_unit(
                membership_id=self.membership.pk,
                unit_id=self.unit1.pk,
            )

    def test_assignment_rejects_inactive_unit(self):
        self.unit1.is_active = False
        self.unit1.save(update_fields=("is_active",))

        with self.assertRaises(ValidationError):
            assign_staff_to_unit(
                membership_id=self.membership.pk,
                unit_id=self.unit1.pk,
            )

    def test_assignment_rejects_unit_from_another_association(self):
        other_unit = OrganizationalUnit.objects.create(
            association=self.other_association,
            name="واحد دیگر",
            code="OTHER-ASSIGNMENT",
        )
        with self.assertRaises(ValidationError):
            assign_staff_to_unit(
                membership_id=self.membership.pk,
                unit_id=other_unit.pk,
            )

    def test_second_primary_assignment_is_rejected(self):
        UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit1,
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=5),
        )
        with self.assertRaises(ValidationError):
            assign_staff_to_unit(
                membership_id=self.membership.pk,
                unit_id=self.unit2.pk,
                is_primary=True,
            )

    def test_transfer_closes_previous_primary_assignment(self):
        old_assignment = UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit1,
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=10),
        )
        new_assignment = transfer_primary_assignment(
            membership_id=self.membership.pk,
            unit_id=self.unit2.pk,
            title="مسئول واحد دادسرا",
            effective_date=self.today,
        )
        old_assignment.refresh_from_db()
        self.assertFalse(old_assignment.is_active)
        self.assertEqual(old_assignment.ended_at, self.today)
        self.assertTrue(new_assignment.is_active)
        self.assertTrue(new_assignment.is_primary)
        self.assertEqual(new_assignment.unit_id, self.unit2.pk)
        self.assertEqual(
            UnitAssignment.objects.filter(
                membership=self.membership,
                is_active=True,
                is_primary=True,
            ).count(),
            1,
        )

    def test_transfer_promotes_existing_secondary_assignment(self):
        UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit1,
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=10),
        )
        secondary = UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit2,
            is_primary=False,
            is_active=True,
            started_at=self.today - timedelta(days=5),
        )
        result = transfer_primary_assignment(
            membership_id=self.membership.pk,
            unit_id=self.unit2.pk,
            effective_date=self.today,
        )
        secondary.refresh_from_db()
        self.assertEqual(result.pk, secondary.pk)
        self.assertTrue(secondary.is_active)
        self.assertTrue(secondary.is_primary)

    def test_end_unit_assignment_preserves_history(self):
        assignment = UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit1,
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=5),
        )
        result = end_unit_assignment(
            assignment_id=assignment.pk,
            ended_at=self.today,
        )
        self.assertFalse(result.is_active)
        self.assertEqual(result.ended_at, self.today)
        self.assertTrue(UnitAssignment.objects.filter(pk=assignment.pk).exists())

    def test_deactivate_membership_closes_all_active_assignments(self):
        UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit1,
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=10),
        )
        UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit2,
            is_primary=False,
            is_active=True,
            started_at=self.today - timedelta(days=5),
        )
        result = deactivate_staff_membership(
            membership_id=self.membership.pk,
            ended_at=self.today,
        )
        self.assertEqual(result.status, StaffMembership.Status.INACTIVE)
        self.assertEqual(result.ended_at, self.today)
        self.assertEqual(
            UnitAssignment.objects.filter(membership=self.membership, is_active=True).count(),
            0,
        )
        self.assertEqual(
            UnitAssignment.objects.filter(
                membership=self.membership,
                is_active=False,
                ended_at=self.today,
            ).count(),
            2,
        )

    def test_deactivate_unit_rejects_active_assignment(self):
        UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.unit1,
            is_primary=True,
            is_active=True,
            started_at=self.today - timedelta(days=1),
        )
        with self.assertRaises(ValidationError):
            deactivate_organizational_unit(unit_id=self.unit1.pk)

    def test_deactivate_unit_rejects_active_children(self):
        OrganizationalUnit.objects.create(
            association=self.association,
            name="واحد فرزند",
            code="CHILD-DEACTIVATE",
            parent=self.unit1,
        )
        with self.assertRaises(ValidationError):
            deactivate_organizational_unit(unit_id=self.unit1.pk)

    def test_deactivate_unit_succeeds_without_active_children_or_assignments(self):
        result = deactivate_organizational_unit(unit_id=self.unit1.pk)
        self.assertFalse(result.is_active)
