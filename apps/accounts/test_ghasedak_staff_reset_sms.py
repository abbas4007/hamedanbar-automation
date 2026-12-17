import json
import os
from urllib.parse import parse_qs, urlparse
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_staff_password_reset_sms


@override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="test-ghasedak-key", GHASEDAK_TIMEOUT=7)
class GhasedakStaffPasswordResetSmsTests(SimpleTestCase):
    def _mock_response(self, payload):
        response = MagicMock()
        response.status = 200
        response.getcode.return_value = 200
        response.read.return_value = json.dumps(payload).encode("utf-8")
        return response

    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_reset_message_from_association_line(self, urlopen_mock):
        response = self._mock_response({"result": "success", "messageids": 123456})
        urlopen_mock.return_value.__enter__.return_value = response

        result = send_ghasedak_staff_password_reset_sms(
            mobile="09123456789", code="654321"
        )

        self.assertEqual(result["messageids"], 123456)
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.ghasedaksms.com/v2/sms/send/simple")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Apikey"), "test-ghasedak-key")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["sender"], ["100022029"])
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertIn("بازیابی رمز عبور کارکنان", payload["message"][0])
        self.assertIn("654321", payload["message"][0])
        self.assertTrue(payload["message"][0].rstrip().endswith("لغو11"))

    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    @patch("apps.accounts.sms_backends.urlopen")
    def test_rejects_provider_error_response(self, urlopen_mock):
        response = self._mock_response(
            {"result": "error", "messageids": 9, "message": "invalid sender"}
        )
        urlopen_mock.return_value.__enter__.return_value = response

        with self.assertRaisesRegex(RuntimeError, "تأیید نکرد"):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )

    @patch.dict(os.environ, {}, clear=True)
    def test_requires_sender_number(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )

    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"})
    def test_requires_api_key(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )
