from types import SimpleNamespace

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase

from apps.members.membership_policy import ensure_active_membership_for_submission
from apps.members.models import MemberProfile


class ActiveMembershipSubmissionPolicyTests(SimpleTestCase):
    def make_profile(self, member_type, membership_status):
        return SimpleNamespace(
            member_type=member_type,
            membership_status=membership_status,
        )

    def test_active_lawyer_can_submit(self):
        profile = self.make_profile(
            MemberProfile.MemberType.LAWYER,
            MemberProfile.MembershipStatus.ACTIVE,
        )
        self.assertIsNone(ensure_active_membership_for_submission(profile))

    def test_active_trainee_cannot_submit(self):
        profile = self.make_profile(
            MemberProfile.MemberType.TRAINEE,
            MemberProfile.MembershipStatus.ACTIVE,
        )
        with self.assertRaises(PermissionDenied):
            ensure_active_membership_for_submission(profile)

    def test_inactive_lawyer_cannot_submit(self):
        profile = self.make_profile(
            MemberProfile.MemberType.LAWYER,
            MemberProfile.MembershipStatus.INACTIVE,
        )
        with self.assertRaises(PermissionDenied):
            ensure_active_membership_for_submission(profile)

    def test_suspended_lawyer_cannot_submit(self):
        profile = self.make_profile(
            MemberProfile.MemberType.LAWYER,
            MemberProfile.MembershipStatus.SUSPENDED,
        )
        with self.assertRaises(PermissionDenied):
            ensure_active_membership_for_submission(profile)