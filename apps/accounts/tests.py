
from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import Group
from django.urls import reverse
from django.test import override_settings
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.members.models import MemberProfile

from .managers import LAWYERS_GROUP_NAME, CustomUserManager
from .models import OTPCode, User
from .services import (
    OTPAttemptLimitExceeded,
    OTPDeliveryError,
    OTPExpired,
    OTPInvalidCode,
    OTPRateLimitExceeded,
    OTPUserNotFound,
    issue_login_otp,
    verify_login_otp,
)
from .utils import normalize_mobile


class NormalizeMobileTests(TestCase):
    def test_supported_formats_are_normalized(self):
        values = (
            "09123456789",
            "9123456789",
            "+989123456789",
            "00989123456789",
            "989123456789",
            "۹۱۲۳۴۵۶۷۸۹",
            "۰۹۱۲۳۴۵۶۷۸۹",
            "٠٩١٢٣٤٥٦٧٨٩",
            "0912 345 6789",
            "+98 (912) 345-6789",
            "0912.345.6789",
        )
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(normalize_mobile(value), "09123456789")

    def test_invalid_mobile_raises_validation_error(self):
        for value in ("123", "0912345678", "091234567890", "abc", "Ⅻ"):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    normalize_mobile(value)


class UserManagerTests(TestCase):
    def test_create_lawyer_creates_lawyers_group_membership(self):
        lawyer = User.objects.create_lawyer(mobile="+989123456789")
        self.assertTrue(
            lawyer.groups.filter(name=LAWYERS_GROUP_NAME).exists()
        )
        self.assertFalse(lawyer.has_usable_password())

    def test_custom_manager_is_attached(self):
        self.assertIsInstance(User.objects, CustomUserManager)


class OTPServiceTests(TestCase):
    def setUp(self):
        self.lawyer = User.objects.create_lawyer(
            mobile="09123456789",
            first_name="Ali",
            last_name="Ahmadi",
        )

        # OTP eligibility is based on MemberProfile, not Django groups.
        MemberProfile.objects.create(
            user=self.lawyer,
            member_type=MemberProfile.MemberType.LAWYER,
        )

        self.sms_sender = Mock()

    def issue_code(self):
        otp = issue_login_otp(
            "+989123456789",
            sms_sender=self.sms_sender,
        )
        sent_mobile, sent_code = self.sms_sender.call_args.args
        return otp, sent_mobile, sent_code

    def test_issue_otp_stores_hash_and_sends_raw_code(self):
        otp, mobile, raw_code = self.issue_code()

        self.assertEqual(mobile, "09123456789")
        self.assertEqual(len(raw_code), 6)
        self.assertTrue(raw_code.isdigit())
        self.assertTrue(check_password(raw_code, otp.code_hash))
        self.assertNotEqual(otp.code_hash, raw_code)
        self.assertEqual(otp.status, OTPCode.Status.ACTIVE)
        self.assertEqual(otp.attempts, 0)

    def test_only_one_active_code_exists_after_resend(self):
        first, _, _ = self.issue_code()
        second, _, _ = self.issue_code()

        first.refresh_from_db()
        second.refresh_from_db()

        self.assertEqual(first.status, OTPCode.Status.INVALIDATED)
        self.assertEqual(second.status, OTPCode.Status.ACTIVE)

        self.assertEqual(
            OTPCode.objects.filter(
                user=self.lawyer,
                status=OTPCode.Status.ACTIVE,
            ).count(),
            1,
        )

    def test_unknown_or_non_lawyer_mobile_is_rejected(self):
        with self.assertRaises(OTPUserNotFound):
            issue_login_otp(
                "09120000000",
                sms_sender=self.sms_sender,
            )

        employee = User.objects.create_user(
            username="employee",
            password="Strong-password-1",
            mobile="09121111111",
        )

        with self.assertRaises(OTPUserNotFound):
            issue_login_otp(
                employee.mobile,
                sms_sender=self.sms_sender,
            )

    def test_send_rate_limit_is_three_in_ten_minutes(self):
        self.issue_code()
        self.issue_code()
        self.issue_code()

        with self.assertRaises(OTPRateLimitExceeded):
            issue_login_otp(
                self.lawyer.mobile,
                sms_sender=self.sms_sender,
            )

    def test_sms_failure_invalidates_created_code(self):
        failing_sender = Mock(
            side_effect=RuntimeError("provider unavailable")
        )

        with self.assertRaises(OTPDeliveryError):
            issue_login_otp(
                self.lawyer.mobile,
                sms_sender=failing_sender,
            )

        otp = OTPCode.objects.get(user=self.lawyer)

        self.assertEqual(
            otp.status,
            OTPCode.Status.INVALIDATED,
        )

    def test_verify_correct_code_returns_user_and_code_is_single_use(self):
        otp, _, raw_code = self.issue_code()

        verified_user = verify_login_otp(
            self.lawyer.mobile,
            raw_code,
        )

        self.assertEqual(verified_user.pk, self.lawyer.pk)

        otp.refresh_from_db()

        self.assertEqual(otp.status, OTPCode.Status.USED)
        self.assertIsNotNone(otp.verified_at)

        with self.assertRaises(OTPInvalidCode):
            verify_login_otp(
                self.lawyer.mobile,
                raw_code,
            )

    def test_wrong_code_increments_attempts(self):
        otp, _, raw_code = self.issue_code()

        wrong_code = (
            "000000"
            if raw_code != "000000"
            else "000001"
        )

        with self.assertRaises(OTPInvalidCode):
            verify_login_otp(
                self.lawyer.mobile,
                wrong_code,
            )

        otp.refresh_from_db()

        self.assertEqual(otp.attempts, 1)
        self.assertEqual(otp.status, OTPCode.Status.ACTIVE)

    def test_fifth_wrong_attempt_locks_code(self):
        otp, _, raw_code = self.issue_code()

        wrong_code = (
            "000000"
            if raw_code != "000000"
            else "000001"
        )

        for _ in range(4):
            with self.assertRaises(OTPInvalidCode):
                verify_login_otp(
                    self.lawyer.mobile,
                    wrong_code,
                )

        with self.assertRaises(OTPAttemptLimitExceeded):
            verify_login_otp(
                self.lawyer.mobile,
                wrong_code,
            )

        otp.refresh_from_db()

        self.assertEqual(otp.attempts, 5)
        self.assertEqual(otp.status, OTPCode.Status.LOCKED)

    def test_expired_code_is_invalidated(self):
        otp, _, raw_code = self.issue_code()

        OTPCode.objects.filter(pk=otp.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )

        with self.assertRaises(OTPExpired):
            verify_login_otp(
                self.lawyer.mobile,
                raw_code,
            )

        otp.refresh_from_db()

        self.assertEqual(
            otp.status,
            OTPCode.Status.INVALIDATED,
        )

    def test_persian_digits_are_accepted_for_otp(self):
        otp, _, raw_code = self.issue_code()

        persian_code = "".join(
            str(int(char))
            for char in raw_code
        )

        persian_code = persian_code.translate(
            str.maketrans(
                "0123456789",
                "۰۱۲۳۴۵۶۷۸۹",
            )
        )

        self.assertEqual(
            verify_login_otp(
                self.lawyer.mobile,
                persian_code,
            ).pk,
            self.lawyer.pk,
        )

    def test_mobile_must_be_valid(self):
        with self.assertRaises(ValidationError):
            issue_login_otp(
                "123",
                sms_sender=self.sms_sender,
            )


class OTPModelTests(TestCase):
    def test_otp_string_masks_mobile(self):
        lawyer = User.objects.create_lawyer(
            mobile="09123456789"
        )

        otp = OTPCode.objects.create(
            user=lawyer,
            mobile=lawyer.mobile,
            code_hash="not-a-real-hash",
            expires_at=timezone.now() + timedelta(minutes=2),
        )

        self.assertIn("0912****89", str(otp))
        self.assertNotIn("09123456789", str(otp))


@override_settings(
    AUTHENTICATION_BACKENDS=[
        "django.contrib.auth.backends.ModelBackend"
    ],
    LOGIN_REDIRECT_URL="/home/",
    STAFF_LOGIN_REDIRECT_URL="/staff/home/",
    LAWYER_LOGIN_REDIRECT_URL="/lawyer/home/",
)
class AuthenticationViewTests(TestCase):
    def setUp(self):
        self.lawyer = User.objects.create_lawyer(
            mobile="09123456789",
            first_name="Ali",
            last_name="Ahmadi",
        )

        # A lawyer account must also have a valid membership profile.
        MemberProfile.objects.create(
            user=self.lawyer,
            member_type=MemberProfile.MemberType.LAWYER,
        )

        self.employee = User.objects.create_user(
            username="employee01",
            password="Strong-Password-123",
            is_active=True,
        )

        employee_group, _ = Group.objects.get_or_create(
            name="Employees"
        )

        self.employee.groups.add(employee_group)

    def test_staff_can_login_with_username_and_password(self):
        response = self.client.post(
            reverse("accounts:staff_login"),
            {
                "username": "employee01",
                "password": "Strong-Password-123",
            },
        )

        self.assertRedirects(
            response,
            "/staff/home/",
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.client.session.get("_auth_user_id"),
            str(self.employee.pk),
        )

    def test_lawyer_cannot_login_through_staff_endpoint(self):
        self.lawyer.set_password("Lawyer-Password-123")
        self.lawyer.save(update_fields=("password",))

        response = self.client.post(
            reverse("accounts:staff_login"),
            {
                "username": self.lawyer.username,
                "password": "Lawyer-Password-123",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_lawyer_login_stores_mobile_in_session_not_otp(self):
        with patch(
            "apps.accounts.services.send_otp_sms"
        ) as sms_sender:
            response = self.client.post(
                reverse("accounts:lawyer_login"),
                {"mobile": "+989123456789"},
            )

        self.assertRedirects(
            response,
            reverse("accounts:verify_otp"),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.client.session.get("accounts_otp_mobile"),
            "09123456789",
        )

        self.assertNotIn("otp", self.client.session)
        sms_sender.assert_called_once()

    def test_unknown_mobile_gets_same_public_redirect(self):
        response = self.client.post(
            reverse("accounts:lawyer_login"),
            {"mobile": "09120000000"},
        )

        self.assertRedirects(
            response,
            reverse("accounts:verify_otp"),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.client.session.get("accounts_otp_mobile"),
            "09120000000",
        )

    def test_otp_verification_authenticates_lawyer(self):
        with patch(
            "apps.accounts.services.send_otp_sms"
        ) as sms_sender:
            self.client.post(
                reverse("accounts:lawyer_login"),
                {"mobile": self.lawyer.mobile},
            )

            raw_code = sms_sender.call_args.args[1]

        response = self.client.post(
            reverse("accounts:verify_otp"),
            {
                "otp": raw_code,
                "mobile": "09129999999",
            },
        )

        self.assertRedirects(
            response,
            "/accounts/lawyer/portal/",
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.client.session.get("_auth_user_id"),
            str(self.lawyer.pk),
        )

        self.assertNotIn(
            "accounts_otp_mobile",
            self.client.session,
        )

    def test_posted_hidden_mobile_is_ignored_without_session_challenge(self):
        response = self.client.post(
            reverse("accounts:verify_otp"),
            {
                "mobile": self.lawyer.mobile,
                "otp": "123456",
            },
        )

        self.assertRedirects(
            response,
            reverse("accounts:lawyer_login"),
            fetch_redirect_response=False,
        )

        self.assertNotIn("_auth_user_id", self.client.session)

    def test_wrong_otp_does_not_clear_pending_mobile(self):
        with patch("apps.accounts.services.send_otp_sms"):
            self.client.post(
                reverse("accounts:lawyer_login"),
                {"mobile": self.lawyer.mobile},
            )

        active_otp = OTPCode.objects.get(
            user=self.lawyer,
            status=OTPCode.Status.ACTIVE,
        )

        wrong_code = "000000"

        if check_password(
            wrong_code,
            active_otp.code_hash,
        ):
            wrong_code = "000001"

        response = self.client.post(
            reverse("accounts:verify_otp"),
            {"otp": wrong_code},
        )

        self.assertRedirects(
            response,
            reverse("accounts:verify_otp"),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.client.session.get("accounts_otp_mobile"),
            self.lawyer.mobile,
        )

        self.assertNotIn("_auth_user_id", self.client.session)

    def test_resend_uses_session_mobile_not_posted_mobile(self):
        session = self.client.session
        session["accounts_otp_mobile"] = self.lawyer.mobile
        session.save()

        with patch(
            "apps.accounts.views.issue_login_otp"
        ) as issue_mock:
            response = self.client.post(
                reverse("accounts:resend_otp"),
                {"mobile": "09129999999"},
            )

        self.assertEqual(response.status_code, 200)

        issue_mock.assert_called_once_with(
            self.lawyer.mobile
        )

    def test_staff_logout_requires_post_and_redirects_to_staff_login(self):
        self.client.force_login(self.employee)

        response = self.client.post(reverse("accounts:logout"))

        self.assertRedirects(
            response,
            reverse("accounts:staff_login"),
            fetch_redirect_response=False,
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_lawyer_logout_redirects_to_lawyer_login(self):
        self.client.force_login(self.lawyer)

        response = self.client.post(reverse("accounts:logout"))

        self.assertRedirects(
            response,
            reverse("accounts:lawyer_login"),
            fetch_redirect_response=False,
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_post(self):
        self.client.force_login(self.employee)

        response = self.client.get(reverse("accounts:logout"))

        self.assertEqual(response.status_code, 405)
        self.assertEqual(
            self.client.session.get("_auth_user_id"),
            str(self.employee.pk),
        )
