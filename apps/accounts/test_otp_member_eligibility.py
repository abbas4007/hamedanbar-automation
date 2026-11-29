
from uuid import uuid4

from django.contrib.auth.models import Group
from django.test import TestCase

from apps.accounts.models import User
from apps.accounts.services import (
    OTPUserNotFound,
    issue_login_otp,
    verify_login_otp,
)
from apps.members.models import MemberProfile


class OTPMemberEligibilityTests(TestCase):

    def create_user(self, mobile, *, is_active=True):
        return User.objects.create_user(
            username=f"otp-{uuid4().hex}",
            mobile=mobile,
            password=None,
            is_active=is_active,
        )

    def create_profile(
        self,
        user,
        *,
        member_type,
        membership_status=MemberProfile.MembershipStatus.ACTIVE,
    ):
        return MemberProfile.objects.create(
            user=user,
            member_type=member_type,
            membership_status=membership_status,
        )

    def request_and_verify_otp(self, mobile):
        sent_codes = []

        def fake_sms_sender(destination, code):
            sent_codes.append((destination, code))

        issue_login_otp(
            mobile,
            sms_sender=fake_sms_sender,
        )

        self.assertEqual(len(sent_codes), 1)

        destination, code = sent_codes[0]

        self.assertEqual(destination, mobile)

        return verify_login_otp(destination, code)

    def test_lawyer_can_login_without_django_group(self):
        mobile = "09120000001"
        user = self.create_user(mobile)

        self.create_profile(
            user,
            member_type=MemberProfile.MemberType.LAWYER,
        )

        self.assertFalse(user.groups.exists())

        authenticated_user = self.request_and_verify_otp(mobile)

        self.assertEqual(authenticated_user.pk, user.pk)

    def test_trainee_can_login_without_django_group(self):
        mobile = "09120000002"
        user = self.create_user(mobile)

        self.create_profile(
            user,
            member_type=MemberProfile.MemberType.TRAINEE,
        )

        authenticated_user = self.request_and_verify_otp(mobile)

        self.assertEqual(authenticated_user.pk, user.pk)

    def test_suspended_member_can_access_official_notifications(self):
        mobile = "09120000003"
        user = self.create_user(mobile)

        self.create_profile(
            user,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=(
                MemberProfile.MembershipStatus.SUSPENDED
            ),
        )

        authenticated_user = self.request_and_verify_otp(mobile)

        self.assertEqual(authenticated_user.pk, user.pk)

    def test_inactive_membership_does_not_disable_account_login(self):
        mobile = "09120000004"
        user = self.create_user(mobile)

        self.create_profile(
            user,
            member_type=MemberProfile.MemberType.TRAINEE,
            membership_status=(
                MemberProfile.MembershipStatus.INACTIVE
            ),
        )

        authenticated_user = self.request_and_verify_otp(mobile)

        self.assertEqual(authenticated_user.pk, user.pk)

    def test_django_group_without_member_profile_is_not_enough(self):
        mobile = "09120000005"
        user = self.create_user(mobile)

        members_group, _ = Group.objects.get_or_create(
            name="Members"
        )

        user.groups.add(members_group)

        with self.assertRaises(OTPUserNotFound):
            issue_login_otp(
                mobile,
                sms_sender=lambda destination, code: None,
            )

    def test_inactive_user_cannot_request_otp(self):
        mobile = "09120000006"
        user = self.create_user(
            mobile,
            is_active=False,
        )

        self.create_profile(
            user,
            member_type=MemberProfile.MemberType.LAWYER,
        )

        with self.assertRaises(OTPUserNotFound):
            issue_login_otp(
                mobile,
                sms_sender=lambda destination, code: None,
            )
