from types import SimpleNamespace

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase

from apps.members.membership_policy import ensure_active_membership_for_submission
from apps.members.models import MemberProfile


class ActiveMembershipSubmissionPolicyTests(SimpleTestCase):
    def test_active_member_can_submit(self):
        profile = SimpleNamespace(membership_status=MemberProfile.MembershipStatus.ACTIVE)
        self.assertIsNone(ensure_active_membership_for_submission(profile))

    def test_inactive_member_cannot_submit(self):
        profile = SimpleNamespace(membership_status=MemberProfile.MembershipStatus.INACTIVE)
        with self.assertRaises(PermissionDenied):
            ensure_active_membership_for_submission(profile)

    def test_suspended_member_cannot_submit(self):
        profile = SimpleNamespace(membership_status=MemberProfile.MembershipStatus.SUSPENDED)
        with self.assertRaises(PermissionDenied):
            ensure_active_membership_for_submission(profile)
