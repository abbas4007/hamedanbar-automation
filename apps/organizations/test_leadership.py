from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME

from .leadership_models import AssociationLeadershipAssignment
from .leadership_permissions import (
    active_association_leadership,
    has_active_association_role,
    require_active_association_role,
)
from .leadership_services import (
    assign_association_leadership_role,
    end_association_leadership_role,
)
from .models import Association, StaffMembership
from .permissions import managed_association_ids
from .services import deactivate_staff_membership

User = get_user_model()


class AssociationLeadershipTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.association = Association.objects.create(
            name="کانون وکلای همدان",
            code="HAM-LEADERSHIP",
        )
        self.other_association = Association.objects.create(
            name="کانون آزمایشی",
            code="TEST-LEADERSHIP",
        )
        self.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )
        self.president_user = self._create_staff_user("leader_president")
        self.manager_user = self._create_staff_user("leader_internal")
        self.other_user = self._create_staff_user("leader_other")
        self.president_membership = self._create_membership(
            self.president_user, self.association
        )
        self.manager_membership = self._create_membership(
            self.manager_user, self.association
        )
        self.other_membership = self._create_membership(
            self.other_user, self.other_association
        )

    def _create_staff_user(self, username):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )
        user.groups.add(self.employee_group)
        return user

    def _create_membership(self, user, association):
        return StaffMembership.objects.create(
            user=user,
            association=association,
            joined_at=self.today - timedelta(days=60),
        )

    def _create_legacy_president_assignment(self, membership):
        """Represent a pre-separation row without using the new-assignment service."""
        legacy = AssociationLeadershipAssignment(
            association=membership.association,
            membership=membership,
            role=AssociationLeadershipAssignment.Role.PRESIDENT,
            started_at=self.today - timedelta(days=30),
            created_at=timezone.now(),
        )
        legacy.save_base(raw=True, force_insert=True)
        return AssociationLeadershipAssignment.objects.get(pk=legacy.pk)

    def test_new_employee_leadership_is_internal_manager_only_and_legacy_president_remains_readable(self):
        legacy_president = self._create_legacy_president_assignment(self.president_membership)
        internal_manager = assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.manager_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )
        self.assertEqual(legacy_president.get_role_display(), "رئیس کانون")
        self.assertEqual(internal_manager.get_role_display(), "مدیر داخلی")
        self.assertTrue(has_active_association_role(
            self.president_user, self.association, AssociationLeadershipAssignment.Role.PRESIDENT
        ))
        self.assertTrue(has_active_association_role(
            self.manager_user, self.association, AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
        ))

    def test_new_employee_president_assignment_is_rejected(self):
        with self.assertRaises(ValidationError):
            assign_association_leadership_role(
                association_id=self.association.pk,
                membership_id=self.president_membership.pk,
                role=AssociationLeadershipAssignment.Role.PRESIDENT,
            )

    def test_leadership_form_exposes_only_employee_internal_manager(self):
        from apps.accounts.staff_organization_forms import AssociationLeadershipManagementForm
        from apps.organizations.leadership_admin_forms import AssociationLeadershipAssignmentAdminForm
        form = AssociationLeadershipManagementForm()
        self.assertNotIn("role", form.fields)
        self.assertEqual(form.fields["membership"].label, "کارمند کانون")
        admin_form = AssociationLeadershipAssignmentAdminForm()
        self.assertEqual(
            list(admin_form.fields["role"].choices),
            [(AssociationLeadershipAssignment.Role.INTERNAL_MANAGER, "مدیر داخلی")],
        )

    def test_model_rejects_direct_new_employee_president_row(self):
        with self.assertRaises(ValidationError):
            AssociationLeadershipAssignment.objects.create(
                association=self.association,
                membership=self.president_membership,
                role=AssociationLeadershipAssignment.Role.PRESIDENT,
                started_at=self.today,
            )


    def test_only_one_active_person_can_hold_each_association_role(self):
        assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.president_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        with self.assertRaises(ValidationError):
            assign_association_leadership_role(
                association_id=self.association.pk,
                membership_id=self.manager_membership.pk,
                role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            )


    def test_membership_from_another_association_is_rejected(self):
        with self.assertRaises(ValidationError):
            assign_association_leadership_role(
                association_id=self.association.pk,
                membership_id=self.other_membership.pk,
                role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            )

    def test_inactive_membership_cannot_receive_active_role(self):
        self.manager_membership.status = StaffMembership.Status.INACTIVE
        self.manager_membership.ended_at = self.today
        self.manager_membership.save(update_fields=("status", "ended_at"))

        with self.assertRaises(ValidationError):
            assign_association_leadership_role(
                association_id=self.association.pk,
                membership_id=self.manager_membership.pk,
                role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            )

    def test_ended_position_can_be_reassigned(self):
        assignment = assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.president_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )
        end_association_leadership_role(
            assignment_id=assignment.pk,
            ended_at=self.today,
        )

        replacement = assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.manager_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )
        self.assertNotEqual(assignment.pk, replacement.pk)
        self.assertEqual(replacement.membership_id, self.manager_membership.pk)

    def test_membership_deactivation_automatically_ends_leadership(self):
        assignment = assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.president_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        deactivate_staff_membership(
            membership_id=self.president_membership.pk,
            ended_at=self.today,
        )

        assignment.refresh_from_db()
        self.assertEqual(assignment.ended_at, self.today)
        self.assertFalse(
            has_active_association_role(
                self.president_user,
                self.association,
                AssociationLeadershipAssignment.Role.PRESIDENT,
            )
        )

    def test_future_start_date_is_rejected_for_an_active_appointment(self):
        assignment = AssociationLeadershipAssignment(
            association=self.association,
            membership=self.president_membership,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            started_at=self.today + timedelta(days=1),
        )
        with self.assertRaises(ValidationError):
            assignment.full_clean()

    def test_require_role_raises_permission_denied(self):
        with self.assertRaises(PermissionDenied):
            require_active_association_role(
                self.other_user,
                self.association,
                AssociationLeadershipAssignment.Role.PRESIDENT,
            )

    def test_ended_appointment_cannot_be_edited(self):
        assignment = self._create_legacy_president_assignment(self.president_membership)
        end_association_leadership_role(
            assignment_id=assignment.pk,
            ended_at=self.today,
        )

        assignment.refresh_from_db()
        assignment.role = AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
        with self.assertRaises(ValidationError):
            assignment.save()

        assignment.refresh_from_db()
        self.assertEqual(assignment.role, AssociationLeadershipAssignment.Role.PRESIDENT)
        self.assertEqual(assignment.ended_at, self.today)

    def test_active_appointment_allows_only_one_way_closure(self):
        assignment = assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.president_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        assignment.started_at = assignment.started_at - timedelta(days=1)
        with self.assertRaises(ValidationError):
            assignment.save()

        assignment.refresh_from_db()
        assignment.ended_at = self.today
        assignment.save(update_fields=("ended_at",))
        assignment.refresh_from_db()
        self.assertEqual(assignment.ended_at, self.today)

    def test_instance_and_queryset_deletion_are_blocked(self):
        assignment = assign_association_leadership_role(
            association_id=self.association.pk,
            membership_id=self.president_membership.pk,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )

        with self.assertRaises(ValidationError):
            assignment.delete()
        with self.assertRaises(ValidationError):
            AssociationLeadershipAssignment.objects.filter(pk=assignment.pk).delete()
        with self.assertRaises(ValidationError):
            AssociationLeadershipAssignment.objects.filter(pk=assignment.pk).update(
                ended_at=self.today
            )

        self.assertTrue(
            AssociationLeadershipAssignment.objects.filter(pk=assignment.pk).exists()
        )


    # HMB_ASSOCIATION_LEADERSHIP_SEPARATION_V1: old president rows remain endable, but cannot be created anew.
    def test_legacy_president_record_can_still_be_ended(self):
        assignment = self._create_legacy_president_assignment(self.president_membership)
        ended = end_association_leadership_role(assignment_id=assignment.pk, ended_at=self.today)
        self.assertEqual(ended.ended_at, self.today)
        self.assertEqual(ended.role, AssociationLeadershipAssignment.Role.PRESIDENT)
