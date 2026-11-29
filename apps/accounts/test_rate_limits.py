from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from .managers import EMPLOYEES_GROUP_NAME
from .models import User
from .rate_limits import get_client_ip
from .services import OTPInvalidCode


TEST_LIMITS = {
    "staff_login_ip": (10, 900),
    "staff_login_identity_ip": (2, 900),
    "lawyer_otp_issue_ip": (2, 600),
    "lawyer_otp_verify_ip": (2, 600),
}


@override_settings(ACCOUNTS_RATE_LIMITS=TEST_LIMITS)
class AuthenticationRequestRateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.employee = User.objects.create_user(
            username="rate-limit-employee",
            password="Correct-Password-123",
        )
        group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.employee.groups.add(group)

    def test_staff_login_is_limited_by_ip_and_username_pair(self):
        url = reverse("accounts:staff_login")
        payload = {"username": self.employee.username, "password": "wrong"}

        first = self.client.post(url, payload, REMOTE_ADDR="198.51.100.10")
        second = self.client.post(url, payload, REMOTE_ADDR="198.51.100.10")
        third = self.client.post(url, payload, REMOTE_ADDR="198.51.100.10")

        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(third.status_code, 429)
        self.assertEqual(third.headers["Retry-After"], "900")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_staff_ip_limit_applies_across_different_usernames(self):

        with override_settings(
            ACCOUNTS_RATE_LIMITS={
                **TEST_LIMITS,
                "staff_login_ip": (2, 900),
                "staff_login_identity_ip": (10, 900),
            }
        ):
            url = reverse("accounts:staff_login")
            first = self.client.post(
                url,
                {"username": "unknown-one", "password": "wrong"},
                REMOTE_ADDR="198.51.100.11",
            )
            second = self.client.post(
                url,
                {"username": "unknown-two", "password": "wrong"},
                REMOTE_ADDR="198.51.100.11",
            )
            third = self.client.post(
                url,
                {"username": "unknown-three", "password": "wrong"},
                REMOTE_ADDR="198.51.100.11",
            )

        self.assertEqual([first.status_code, second.status_code, third.status_code], [400, 400, 429])

    def test_otp_initial_send_and_resend_share_one_ip_budget(self):
        with patch("apps.accounts.views.issue_login_otp") as issue_mock:
            first = self.client.post(
                reverse("accounts:lawyer_login"),
                {"mobile": "09123456789"},
                REMOTE_ADDR="198.51.100.20",
            )
            second = self.client.post(
                reverse("accounts:resend_otp"),
                REMOTE_ADDR="198.51.100.20",
            )
            third = self.client.post(
                reverse("accounts:resend_otp"),
                REMOTE_ADDR="198.51.100.20",
            )

        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(third.status_code, 429)
        self.assertEqual(third.headers["Retry-After"], "600")
        self.assertEqual(issue_mock.call_count, 2)

    def test_otp_verification_has_an_additional_ip_budget(self):
        session = self.client.session
        session["accounts_otp_mobile"] = "09123456789"
        session.save()

        with patch(
            "apps.accounts.views.verify_login_otp",
            side_effect=OTPInvalidCode,
        ):
            first = self.client.post(
                reverse("accounts:verify_otp"),
                {"otp": "000000"},
                REMOTE_ADDR="198.51.100.30",
            )
            second = self.client.post(
                reverse("accounts:verify_otp"),
                {"otp": "000000"},
                REMOTE_ADDR="198.51.100.30",
            )
            third = self.client.post(
                reverse("accounts:verify_otp"),
                {"otp": "000000"},
                REMOTE_ADDR="198.51.100.30",
            )

        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(third.status_code, 429)
        self.assertEqual(third.headers["Retry-After"], "600")

    def test_trusted_proxy_header_is_ignored_unless_remote_is_trusted(self):
        request = RequestFactory().get(
            "/accounts/staff/login/",
            HTTP_X_REAL_IP="203.0.113.45",
            HTTP_X_FORWARDED_FOR="203.0.113.46",
        )
        request.META["REMOTE_ADDR"] = "10.10.0.5"

        with override_settings(ACCOUNTS_TRUSTED_PROXY_IPS=[]):
            self.assertEqual(get_client_ip(request), "10.10.0.5")

        with override_settings(ACCOUNTS_TRUSTED_PROXY_IPS=["10.10.0.0/16"]):
            self.assertEqual(get_client_ip(request), "203.0.113.45")

    def test_unavailable_cache_fails_closed_for_staff_login(self):
        from .rate_limits import RateLimitBackendUnavailable

        with patch(
            "apps.accounts.rate_limits._increment_counter",
            side_effect=RateLimitBackendUnavailable("cache down"),
        ):
            response = self.client.post(
                reverse("accounts:staff_login"),
                {"username": self.employee.username, "password": "anything"},
                REMOTE_ADDR="198.51.100.40",
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
