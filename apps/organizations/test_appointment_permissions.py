from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from apps.members.models import MemberProfile

from .appointment_models import (
    MemberAssociationMembership,
    OrganizationalPosition,
)
from .appointment_permissions import (
    active_organizational_appointments,
    has_active_organizational_position,
    require_active_organizational_position,
)
from .appointment_services import (
    assign_appointment,
    end_appointment,
)
from .models import Association


User = get_user_model()


class OrganizationalAppointmentPermissionTests(TestCase):

    def setUp(self):
        self.today = timezone.localdate()

        # -------------------------------------------------
        # Association
        # -------------------------------------------------

        self.association = Association.objects.create(
            name="کانون وکلای همدان",
            code="HAM-PERMISSION",
        )

        self.other_association = Association.objects.create(
            name="کانون آزمایشی",
            code="OTHER-PERMISSION",
        )

        # -------------------------------------------------
        # Authorized operator
        # -------------------------------------------------

        self.actor = User.objects.create_user(
            username="permission_operator",
            password="test-password",
        )

        required_permissions = {
            "assign_organizational_appointments",
            "end_organizational_appointments",
            "view_organizational_appointments",
        }

        permissions = Permission.objects.filter(
            content_type__app_label="organizations",
            content_type__model="organizationalappointment",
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
        # Lawyer user and profile
        # -------------------------------------------------

        self.member_user = User.objects.create_user(
            username="permission_lawyer",
            password="test-password",
        )

        self.profile = MemberProfile.objects.create(
            user=self.member_user,
            first_name="وکیل",
            last_name="آزمایشی",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )

        # -------------------------------------------------
        # Professional association membership
        # -------------------------------------------------

        self.member_membership = MemberAssociationMembership.objects.create(
            member_profile=self.profile,
            association=self.association,
            started_at=self.today - timedelta(days=60),
        )

        # -------------------------------------------------
        # Organizational position
        # -------------------------------------------------

        self.position = OrganizationalPosition.objects.create(
            association=self.association,
            code="permission_president",
            title="رئیس آزمایشی",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=1,
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=False,
        )

        # -------------------------------------------------
        # Initial appointment
        # -------------------------------------------------

        self.appointment = assign_appointment(
            actor=self.actor,
            association_id=self.association.pk,
            position_id=self.position.pk,
            member_association_membership_id=self.member_membership.pk,
        )

    # =====================================================
    # Active appointment permissions
    # =====================================================

    def test_holder_can_see_own_active_position(self):
        appointments = active_organizational_appointments(
            self.member_user
        )

        self.assertEqual(len(appointments), 1)

        self.assertEqual(
            appointments[0].position.code,
            "permission_president",
        )

        self.assertEqual(
            appointments[0].pk,
            self.appointment.pk,
        )

    def test_has_active_position_returns_true_for_holder(self):
        self.assertTrue(
            has_active_organizational_position(
                self.member_user,
                self.association,
                "permission_president",
            )
        )

    def test_another_user_cannot_use_someone_elses_position(self):
        another_user = User.objects.create_user(
            username="permission_other",
            password="test-password",
        )

        self.assertFalse(
            has_active_organizational_position(
                another_user,
                self.association,
                "permission_president",
            )
        )

    # =====================================================
    # Appointment lifecycle
    # =====================================================

    def test_ended_appointment_is_not_active(self):
        end_appointment(
            actor=self.actor,
            appointment_id=self.appointment.pk,
            ended_at=self.today,
        )

        self.assertFalse(
            has_active_organizational_position(
                self.member_user,
                self.association,
                "permission_president",
            )
        )

        appointments = active_organizational_appointments(
            self.member_user
        )

        self.assertEqual(appointments, [])

    # =====================================================
    # Position and membership eligibility
    # =====================================================

    def test_inactive_position_is_not_authorized(self):
        self.position.is_active = False
        self.position.save()

        self.assertFalse(
            has_active_organizational_position(
                self.member_user,
                self.association,
                "permission_president",
            )
        )

    def test_inactive_professional_membership_is_not_authorized(self):
        self.profile.membership_status = (
            MemberProfile.MembershipStatus.SUSPENDED
        )

        self.profile.save(
            update_fields=("membership_status",)
        )

        self.assertFalse(
            has_active_organizational_position(
                self.member_user,
                self.association,
                "permission_president",
            )
        )

    def test_inactive_user_is_not_authorized(self):
        self.member_user.is_active = False

        self.member_user.save(
            update_fields=("is_active",)
        )

        self.assertFalse(
            has_active_organizational_position(
                self.member_user,
                self.association,
                "permission_president",
            )
        )

    def test_another_association_does_not_grant_position(self):
        self.assertFalse(
            has_active_organizational_position(
                self.member_user,
                self.other_association,
                "permission_president",
            )
        )

    # =====================================================
    # Required permission tests
    # =====================================================

    def test_require_position_raises_permission_denied(self):
        another_user = User.objects.create_user(
            username="permission_denied",
            password="test-password",
        )

        with self.assertRaises(PermissionDenied):
            require_active_organizational_position(
                another_user,
                self.association,
                "permission_president",
            )

    def test_require_position_returns_true_for_holder(self):
        self.assertTrue(
            require_active_organizational_position(
                self.member_user,
                self.association,
                "permission_president",
            )
        )