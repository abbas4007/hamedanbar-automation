from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings

from apps.accounts.development_sms_models import DevelopmentSMSMessage
from apps.accounts.sms_backends import (
    send_ghasedak_rejection_sms,
    send_ghasedak_returned_sms,
    send_ghasedak_single_sms,
    send_ghasedak_staff_password_reset_sms,
    send_ghasedak_tracking_sms,
)


class InternalSMSBackendTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="internal_sms_user",
            password="test-pass-123",
            mobile="09121112233",
        )

    @override_settings(DEBUG=True, SMS_DELIVERY_MODE="internal")
    def test_member_otp_is_recorded_without_provider(self):
        result = send_ghasedak_single_sms(mobile="09121112233", code="123456")
        row = DevelopmentSMSMessage.objects.get(pk=result["record_id"])
        self.assertTrue(result["internal"])
        self.assertEqual(row.kind, DevelopmentSMSMessage.Kind.MEMBER_OTP)
        self.assertIn("123456", row.message)
        self.assertTrue(row.is_sensitive)
        self.assertEqual(row.recipient, self.user)

    @override_settings(DEBUG=True, SMS_DELIVERY_MODE="internal")
    def test_staff_password_reset_is_recorded_and_marked_sensitive(self):
        result = send_ghasedak_staff_password_reset_sms(mobile="09121112233", code="654321")
        row = DevelopmentSMSMessage.objects.get(pk=result["record_id"])
        self.assertEqual(row.kind, DevelopmentSMSMessage.Kind.STAFF_PASSWORD_RESET)
        self.assertTrue(row.is_sensitive)

    @override_settings(DEBUG=True, SMS_DELIVERY_MODE="internal")
    def test_tracking_sms_is_recorded(self):
        result = send_ghasedak_tracking_sms(
            mobile="09121112233", tracking_code="OR-1405-000001", member_type="lawyer"
        )
        row = DevelopmentSMSMessage.objects.get(pk=result["record_id"])
        self.assertEqual(row.kind, DevelopmentSMSMessage.Kind.TRACKING)
        self.assertIn("OR-1405-000001", row.message)

    @override_settings(DEBUG=True, SMS_DELIVERY_MODE="internal")
    def test_return_sms_is_recorded(self):
        result = send_ghasedak_returned_sms(
            mobile="09121112233", tracking_code="OR-1405-000002", member_type="trainee"
        )
        row = DevelopmentSMSMessage.objects.get(pk=result["record_id"])
        self.assertEqual(row.kind, DevelopmentSMSMessage.Kind.RETURNED)
        self.assertIn("برای رفع نقص عودت شد", row.message)

    @override_settings(DEBUG=True, SMS_DELIVERY_MODE="internal")
    def test_rejection_tracking_path_is_recorded(self):
        result = send_ghasedak_tracking_sms(
            mobile="09121112233",
            tracking_code="OR-1405-000003",
            member_type="lawyer",
            rejection_reason="نقص مدارک",
        )
        row = DevelopmentSMSMessage.objects.get(pk=result["record_id"])
        self.assertEqual(row.kind, DevelopmentSMSMessage.Kind.REJECTION)
        self.assertIn("نقص مدارک", row.message)


    @override_settings(DEBUG=True, SMS_DELIVERY_MODE="internal")
    def test_explicit_rejection_backend_is_recorded(self):
        result = send_ghasedak_rejection_sms(
            mobile="09121112233",
            tracking_code="OR-1405-000004",
            member_type="lawyer",
            reason="نقص مدارک",
        )
        row = DevelopmentSMSMessage.objects.get(pk=result["record_id"])
        self.assertEqual(row.kind, DevelopmentSMSMessage.Kind.REJECTION)
        self.assertIn("نقص مدارک", row.message)

    @override_settings(DEBUG=False, SMS_DELIVERY_MODE="internal")
    def test_internal_mode_is_forbidden_outside_debug(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09121112233", code="123456")
