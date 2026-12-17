from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.members.models import MemberProfile

from .appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from .appointment_services import (
    assign_appointment,
    end_appointment,
)
from .models import Association, StaffMembership
from .services import deactivate_staff_membership


User = get_user_model()


class OrganizationalAppointmentServiceTests(TestCase):

    def setUp(self):
        self.today = timezone.localdate()

        # -------------------------------------------------
        # Associations
        # -------------------------------------------------

        self.association = Association.objects.create(
            name="کانون وکلای همدان",
            code="HAM-APPOINTMENT",
        )

        self.other_association = Association.objects.create(
            name="کانون آزمایشی",
            code="OTHER-APPOINTMENT",
        )

        # -------------------------------------------------
        # Employee group
        # -------------------------------------------------

        self.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )

        # -------------------------------------------------
        # Authorized operator
        # -------------------------------------------------

        self.actor = User.objects.create_user(
            username="appointment_operator",
            password="test-password",
        )

        required_permissions = {
            "assign_organizational_appointments",
            "end_organizational_appointments",
            "view_organizational_appointments",
        }

        permissions = Permission.objects.filter(
            content_type__app_label="organizations",
            codename__in=required_permissions,
        )

        found_permissions = set(
            permissions.values_list("codename", flat=True)
        )

        missing_permissions = required_permissions - found_permissions

        self.assertFalse(
            missing_permissions,
            msg=f"مجوزهای موردنیاز ایجاد نشده‌اند: {missing_permissions}",
        )

        self.actor.user_permissions.add(*permissions)

        # -------------------------------------------------
        # Staff membership
        # -------------------------------------------------

        self.staff_user = self._create_staff_user(
            "appointment_staff"
        )

        self.staff_membership = self._create_staff_membership(
            self.staff_user,
            self.association,
        )

        # -------------------------------------------------
        # Professional memberships
        # -------------------------------------------------

        self.member_membership = self._create_member_membership(
            "appointment_lawyer",
            self.association,
        )

        self.other_member_membership = self._create_member_membership(
            "appointment_other_lawyer",
            self.other_association,
        )

        # -------------------------------------------------
        # Organizational positions
        # -------------------------------------------------

        self.president_position = self._create_position(
            code="test_president",
            title="رئیس آزمایشی کانون",
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=False,
            max_active_holders=1,
        )

        self.internal_manager_position = self._create_position(
            code="test_internal_manager",
            title="مدیر داخلی آزمایشی",
            allow_members=False,
            eligible_member_types=[],
            allow_staff=True,
            max_active_holders=1,
        )

        self.unlimited_position = self._create_position(
            code="test_unlimited",
            title="سمت بدون محدودیت ظرفیت",
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=False,
            max_active_holders=None,
        )

    # =====================================================
    # Helper methods
    # =====================================================

    def _create_staff_user(self, username):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )

        user.groups.add(self.employee_group)

        return user

    def _create_staff_membership(self, user, association):
        return StaffMembership.objects.create(
            user=user,
            association=association,
            joined_at=self.today - timedelta(days=60),
        )

    def _create_member_membership(self, username, association):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )

        profile = MemberProfile.objects.create(
            user=user,
            first_name="وکیل",
            last_name=username,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )

        return MemberAssociationMembership.objects.create(
            member_profile=profile,
            association=association,
            started_at=self.today - timedelta(days=60),
        )

    def _create_position(
        self,
        *,
        code,
        title,
        allow_members,
        eligible_member_types,
        allow_staff,
        max_active_holders,
    ):
        return OrganizationalPosition.objects.create(
            association=self.association,
            code=code,
            title=title,
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=max_active_holders,
            allow_members=allow_members,
            eligible_member_types=eligible_member_types,
            allow_staff=allow_staff,
        )

    def _create_legacy_staff_appointment(self):
        """Create a pre-policy employee appointment to verify legacy closure/history."""
        legacy = OrganizationalAppointment(
            association=self.association,
            position=self.internal_manager_position,
            staff_membership=self.staff_membership,
            position_title_snapshot=self.internal_manager_position.title,
            started_at=self.today - timedelta(days=10),
            created_at=timezone.now(),
        )
        # Bypass current create safeguards only to model a row that predates this policy.
        legacy.save_base(raw=True, force_insert=True)
        return OrganizationalAppointment.objects.get(pk=legacy.pk)

    # =====================================================
    # Appointment assignment tests
    # =====================================================

    def test_lawyer_can_receive_eligible_position(self):
        appointment = assign_appointment(
            actor=self.actor,
            association_id=self.association.pk,
            position_id=self.president_position.pk,
            member_association_membership_id=self.member_membership.pk,
        )

        self.assertEqual(
            appointment.member_association_membership_id,
            self.member_membership.pk,
        )

        self.assertIsNone(
            appointment.staff_membership_id
        )

        self.assertEqual(
            appointment.position_title_snapshot,
            self.president_position.title,
        )

    # HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: employees use UnitAssignment/leadership, not member positions.
    def test_employee_cannot_receive_organizational_position(self):
        with self.assertRaises(ValidationError):
            assign_appointment(
                actor=self.actor,
                association_id=self.association.pk,
                position_id=self.internal_manager_position.pk,
                staff_membership_id=self.staff_membership.pk,
            )

        self.assertFalse(
            OrganizationalAppointment.objects.filter(
                staff_membership=self.staff_membership,
                position=self.internal_manager_position,
            ).exists()
        )

    def test_employee_selector_is_absent_from_organizational_appointment_form(self):
        from apps.organizations.appointment_admin_forms import OrganizationalAppointmentAdminForm

        form = OrganizationalAppointmentAdminForm()
        self.assertIn("member_association_membership", form.fields)
        self.assertNotIn("staff_membership", form.fields)
        self.assertNotIn("person_type", form.fields)

        from django.contrib import admin
        from apps.organizations.admin import OrganizationalAppointmentAdmin

        model_admin = OrganizationalAppointmentAdmin(OrganizationalAppointment, admin.site)
        add_fields = model_admin.get_fields(request=None, obj=None)
        self.assertNotIn("staff_membership", add_fields)
        self.assertNotIn("person_type", add_fields)

    def test_employee_eligibility_is_absent_from_position_definition_form(self):
        from apps.organizations.appointment_admin_forms import OrganizationalPositionAdminForm

        form = OrganizationalPositionAdminForm()
        self.assertNotIn("allow_members", form.fields)
        self.assertNotIn("allow_staff", form.fields)

    def test_model_rejects_direct_creation_of_employee_organizational_appointment(self):
        with self.assertRaises(ValidationError):
            OrganizationalAppointment.objects.create(
                association=self.association,
                position=self.internal_manager_position,
                staff_membership=self.staff_membership,
                started_at=self.today,
            )

    def test_membership_from_another_association_is_rejected(self):
        with self.assertRaises(ValidationError):
            assign_appointment(
                actor=self.actor,
                association_id=self.association.pk,
                position_id=self.president_position.pk,
                member_association_membership_id=(
                    self.other_member_membership.pk
                ),
            )

    def test_staff_cannot_receive_member_only_position(self):
        with self.assertRaises(ValidationError):
            assign_appointment(
                actor=self.actor,
                association_id=self.association.pk,
                position_id=self.president_position.pk,
                staff_membership_id=self.staff_membership.pk,
            )

    def test_inactive_position_cannot_receive_appointment(self):
        self.president_position.is_active = False
        self.president_position.save()

        with self.assertRaises(ValidationError):
            assign_appointment(
                actor=self.actor,
                association_id=self.association.pk,
                position_id=self.president_position.pk,
                member_association_membership_id=self.member_membership.pk,
            )

    # =====================================================
    # Capacity and duplicate assignment tests
    # =====================================================

    def test_position_capacity_is_enforced(self):
        assign_appointment(
            actor=self.actor,
            association_id=self.association.pk,
            position_id=self.president_position.pk,
            member_association_membership_id=self.member_membership.pk,
        )

        another_member = self._create_member_membership(
            "appointment_second_lawyer",
            self.association,
        )

        with self.assertRaises(ValidationError):
            assign_appointment(
                actor=self.actor,
                association_id=self.association.pk,
                position_id=self.president_position.pk,
                member_association_membership_id=another_member.pk,
            )

    def test_duplicate_assignment_is_rejected_without_capacity_limit(self):
        assign_appointment(
            actor=self.actor,
            association_id=self.association.pk,
            position_id=self.unlimited_position.pk,
            member_association_membership_id=self.member_membership.pk,
        )

        with self.assertRaises(ValidationError):
            assign_appointment(
                actor=self.actor,
                association_id=self.association.pk,
                position_id=self.unlimited_position.pk,
                member_association_membership_id=self.member_membership.pk,
            )

    # =====================================================
    # Appointment ending and history tests
    # =====================================================

    def test_ending_appointment_preserves_history(self):
        appointment = assign_appointment(
            actor = self.actor,
            association_id = self.association.pk,
            position_id = self.president_position.pk,
            member_association_membership_id = self.member_membership.pk,
            started_at = self.today,
        )

        ended = end_appointment(
            actor=self.actor,
            appointment_id=appointment.pk,
            ended_at=self.today,
        )

        self.assertEqual(
            ended.ended_at,
            self.today,
        )

        # Repeated ending without a new date must be idempotent.
        repeated = end_appointment(
            actor=self.actor,
            appointment_id=appointment.pk,
        )

        self.assertEqual(
            repeated.pk,
            appointment.pk,
        )

        self.assertEqual(
            repeated.ended_at,
            self.today,
        )

        self.assertEqual(
            OrganizationalAppointment.objects.filter(
                pk=appointment.pk
            ).count(),
            1,
        )

    def test_existing_staff_appointment_can_be_ended_after_position_becomes_member_only(self):
        formerly_shared_position = OrganizationalPosition.objects.create(
            association=self.association,
            code="test_shared_then_member_only",
            title="سمت با تغییر ضابطه",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=True,
        )
        appointment = assign_appointment(
            actor=self.actor,
            association_id=self.association.pk,
            position_id=formerly_shared_position.pk,
            staff_membership_id=self.staff_membership.pk,
        )

        # New assignments are now member-only, but an existing staff
        # appointment must still be closable and remain in history.
        formerly_shared_position.allow_staff = False
        formerly_shared_position.save()

        ended = end_appointment(
            actor=self.actor,
            appointment_id=appointment.pk,
            ended_at=self.today,
        )

        self.assertEqual(ended.ended_at, self.today)
        self.assertEqual(
            OrganizationalAppointment.objects.filter(pk=appointment.pk).count(),
            1,
        )

    # =====================================================
    # Staff deactivation tests
    # =====================================================

    def test_staff_deactivation_ends_legacy_staff_appointments(self):
        appointment = self._create_legacy_staff_appointment()

        deactivate_staff_membership(
            membership_id=self.staff_membership.pk,
            ended_at=self.today,
        )

        appointment.refresh_from_db()
        self.staff_membership.refresh_from_db()

        self.assertEqual(
            appointment.ended_at,
            self.today,
        )

        self.assertEqual(
            self.staff_membership.status,
            StaffMembership.Status.INACTIVE,
        )

    def test_staff_deactivation_does_not_end_professional_appointments(self):
        professional_appointment = assign_appointment(
            actor=self.actor,
            association_id=self.association.pk,
            position_id=self.president_position.pk,
            member_association_membership_id=self.member_membership.pk,
        )

        self._create_legacy_staff_appointment()

        deactivate_staff_membership(
            membership_id=self.staff_membership.pk,
            ended_at=self.today,
        )

        professional_appointment.refresh_from_db()

        self.assertIsNone(
            professional_appointment.ended_at
        )