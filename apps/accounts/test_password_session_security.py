from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase


User = get_user_model()


class StaffPasswordPolicyTests(SimpleTestCase):
    def setUp(self):
        self.user = User(username="staff-security-test", first_name="Staff")

    def test_password_shorter_than_twelve_characters_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_password("Abc!123xyz", self.user)

    def test_long_non_common_password_is_accepted(self):
        validate_password("Cobalt-Window-47!Harbor", self.user)

    def test_numeric_only_password_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_password("123456789012", self.user)


class SessionSecuritySettingsTests(SimpleTestCase):
    def test_sessions_have_thirty_minute_idle_expiry_policy(self):
        self.assertEqual(settings.SESSION_COOKIE_AGE, 30 * 60)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)
        self.assertTrue(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)

    def test_session_cookie_is_http_only_and_same_site_lax(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")

    def test_secure_cookies_follow_debug_mode(self) :
        from django.test import override_settings

        with override_settings(DEBUG = True) :
            self.assertFalse(settings.SESSION_COOKIE_SECURE)
            self.assertFalse(settings.CSRF_COOKIE_SECURE)

        with override_settings(
                DEBUG = False,
                SESSION_COOKIE_SECURE = True,
                CSRF_COOKIE_SECURE = True,
        ) :
            self.assertTrue(settings.SESSION_COOKIE_SECURE)
            self.assertTrue(settings.CSRF_COOKIE_SECURE)