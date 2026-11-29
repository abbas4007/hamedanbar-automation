from datetime import timedelta
from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from .managers import EMPLOYEES_GROUP_NAME
from .staff_password_reset_models import StaffPasswordResetCode
from .staff_password_reset_services import (
    StaffPasswordResetInvalid,
    StaffPasswordResetRateLimited,
    get_verified_staff_password_reset_challenge,
    issue_staff_password_reset_code,
    reset_staff_password,
    verify_staff_password_reset_code,
)

User = get_user_model()


class StaffPasswordResetServiceTests(TestCase):
    def setUp(self):
        self.staff_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.staff = User.objects.create_user(
            username="employee-reset-test",
            password="Old-Password-42!Safe",
            mobile="09123456789",
        )
        self.staff.groups.add(self.staff_group)
        self.session_digest = "a" * 64
        self.sms_sender = Mock()

    def _issue(self):
        challenge_id = issue_staff_password_reset_code(
            username=self.staff.username,
            session_digest=self.session_digest,
            sms_sender=self.sms_sender,
        )
        self.assertIsNotNone(challenge_id)
        self.sms_sender.assert_called_once()
        sent_code = self.sms_sender.call_args.args[1]
        return challenge_id, sent_code

    def test_issue_persists_only_hash_and_sends_code_to_saved_mobile(self):
        challenge_id, sent_code = self._issue()
        challenge = StaffPasswordResetCode.objects.get(pk=challenge_id)
        self.assertEqual(self.sms_sender.call_args.args[0], "09123456789")
        self.assertNotEqual(challenge.code_hash, sent_code)
        self.assertEqual(len(challenge.mobile_digest), 64)
        self.assertNotIn("09123456789", challenge.mobile_digest)
        self.assertEqual(challenge.status, StaffPasswordResetCode.Status.ACTIVE)

    def test_non_staff_account_does_not_receive_reset_code(self):
        lawyer = User.objects.create_user(
            username="lawyer-no-reset",
            password="Old-Password-42!Safe",
            mobile="09123456780",
        )
        result = issue_staff_password_reset_code(
            username=lawyer.username,
            session_digest=self.session_digest,
            sms_sender=self.sms_sender,
        )
        self.assertIsNone(result)
        self.sms_sender.assert_not_called()

    def test_wrong_code_increments_attempt_counter(self):
        challenge_id, _sent_code = self._issue()
        self.assertFalse(
            verify_staff_password_reset_code(
                challenge_id=challenge_id,
                code=("999999" if _sent_code != "999999" else "888888"),
                session_digest=self.session_digest,
            )
        )
        challenge = StaffPasswordResetCode.objects.get(pk=challenge_id)
        self.assertEqual(challenge.attempts, 1)
        self.assertEqual(challenge.status, StaffPasswordResetCode.Status.ACTIVE)

    def test_verified_code_allows_password_reset_once(self):
        challenge_id, sent_code = self._issue()
        self.assertTrue(
            verify_staff_password_reset_code(
                challenge_id=challenge_id,
                code=sent_code,
                session_digest=self.session_digest,
            )
        )
        challenge = get_verified_staff_password_reset_challenge(
            challenge_id=challenge_id,
            session_digest=self.session_digest,
        )
        self.assertIsNotNone(challenge)

        reset_staff_password(
            challenge_id=challenge_id,
            session_digest=self.session_digest,
            new_password="New-Harbor-Window-58!Cobalt",
        )
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("New-Harbor-Window-58!Cobalt"))
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, StaffPasswordResetCode.Status.USED)
        with self.assertRaises(StaffPasswordResetInvalid):
            reset_staff_password(
                challenge_id=challenge_id,
                session_digest=self.session_digest,
                new_password="Another-New-Password-58!Safe",
            )

    def test_expired_code_cannot_be_verified(self):
        challenge_id, sent_code = self._issue()
        StaffPasswordResetCode.objects.filter(pk=challenge_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertFalse(
            verify_staff_password_reset_code(
                challenge_id=challenge_id,
                code=sent_code,
                session_digest=self.session_digest,
            )
        )
        self.assertEqual(
            StaffPasswordResetCode.objects.get(pk=challenge_id).status,
            StaffPasswordResetCode.Status.INVALIDATED,
        )

    def test_challenge_cannot_be_used_from_another_session(self):
        challenge_id, sent_code = self._issue()
        self.assertFalse(
            verify_staff_password_reset_code(
                challenge_id=challenge_id,
                code=sent_code,
                session_digest="b" * 64,
            )
        )


    def test_sms_failure_invalidates_created_challenge(self):
        failing_sender = Mock(side_effect=RuntimeError("provider unavailable"))
        result = issue_staff_password_reset_code(
            username=self.staff.username,
            session_digest=self.session_digest,
            sms_sender=failing_sender,
        )
        self.assertIsNone(result)
        challenge = StaffPasswordResetCode.objects.get(user=self.staff)
        self.assertEqual(challenge.status, StaffPasswordResetCode.Status.INVALIDATED)

    def test_account_send_limit_is_enforced(self):
        for _ in range(3):
            issue_staff_password_reset_code(
                username=self.staff.username,
                session_digest=self.session_digest,
                sms_sender=Mock(),
            )
        with self.assertRaises(StaffPasswordResetRateLimited):
            issue_staff_password_reset_code(
                username=self.staff.username,
                session_digest=self.session_digest,
                sms_sender=Mock(),
            )

    def test_challenge_is_invalidated_when_saved_mobile_changes(self):
        challenge_id, sent_code = self._issue()
        self.assertTrue(
            verify_staff_password_reset_code(
                challenge_id=challenge_id,
                code=sent_code,
                session_digest=self.session_digest,
            )
        )
        self.staff.mobile = "09123456780"
        self.staff.save(update_fields=("mobile",))
        challenge = get_verified_staff_password_reset_challenge(
            challenge_id=challenge_id,
            session_digest=self.session_digest,
        )
        self.assertIsNone(challenge)

    def test_password_policy_is_enforced(self):
        challenge_id, sent_code = self._issue()
        self.assertTrue(
            verify_staff_password_reset_code(
                challenge_id=challenge_id,
                code=sent_code,
                session_digest=self.session_digest,
            )
        )
        with self.assertRaises(ValidationError):
            reset_staff_password(
                challenge_id=challenge_id,
                session_digest=self.session_digest,
                new_password="12345678",
            )
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("Old-Password-42!Safe"))
