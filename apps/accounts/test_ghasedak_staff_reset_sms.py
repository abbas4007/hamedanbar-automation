import json
from urllib.parse import parse_qs
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_staff_password_reset_sms


@override_settings(
    DEBUG=True,
    SMS_DELIVERY_MODE="ghasedak",
    SMS_ADMIN_INBOX_CAPTURE_ENABLED=False,
    GHASEDAK_API_KEY="test-ghasedak-key",
    GHASEDAK_SENDER_NUMBER="100022029",
    GHASEDAK_TIMEOUT=7,
)
class GhasedakStaffPasswordResetSmsTests(SimpleTestCase):
    def _mock_response(self, payload):
        response = MagicMock()
        response.status = 200
        response.getcode.return_value = 200
        response.read.return_value = json.dumps(payload).encode("utf-8")
        return response

    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_staff_reset_using_previously_used_api_contract(self, urlopen_mock):
        urlopen_mock.return_value.__enter__.return_value = self._mock_response({
            "result": "success",
            "messageids": 123456,
            "message": "success",
        })

        result = send_ghasedak_staff_password_reset_sms(
            mobile="09123456789", code="654321"
        )

        self.assertEqual(result["messageids"], 123456)
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://api.ghasedak.me/v2/sms/send/simple",
        )
        self.assertEqual(request.get_method(), "POST")
        headers = {key.casefold(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-ghasedak-key")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["linenumber"], ["100022029"])
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertIn("بازیابی رمز عبور کارکنان", payload["message"][0])
        self.assertTrue(payload["message"][0].rstrip().endswith("لغو11"))

    @patch("apps.accounts.sms_backends.urlopen")
    def test_rejects_provider_error_response_without_secrets(self, urlopen_mock):
        urlopen_mock.return_value.__enter__.return_value = self._mock_response({
            "result": "error",
            "messageids": None,
            "message": "sender line is inactive",
        })

        with self.assertRaisesRegex(RuntimeError, "قاصدک ارسال پیامک را تأیید نکرد") as caught:
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )
        self.assertNotIn("654321", str(caught.exception))
        self.assertNotIn("09123456789", str(caught.exception))
        self.assertNotIn("test-ghasedak-key", str(caught.exception))

    @override_settings(GHASEDAK_API_KEY="")
    def test_requires_api_key(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_staff_password_reset_sms(
                mobile="09123456789", code="654321"
            )
