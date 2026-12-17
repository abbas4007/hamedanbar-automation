import json
from urllib.parse import parse_qs
from unittest.mock import Mock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_single_sms


# HMB_GHASEDAK_SINGLE_SMS_LEGACY_TRANSPORT_TEST_V4
@override_settings(
    SMS_DELIVERY_MODE="ghasedak",
    SMS_ADMIN_INBOX_CAPTURE_ENABLED=False,
    GHASEDAK_API_KEY="test-api-key",
    GHASEDAK_TIMEOUT=7,
)
class GhasedakSingleSmsBackendTests(SimpleTestCase):
    def _mock_response(self, body, status=200):
        response = Mock()
        response.status = status
        response.getcode.return_value = status
        response.read.return_value = json.dumps(body).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_login_code_through_existing_v2_single_sms_api(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "result": "success",
            "messageids": "2387931",
        })
        with patch.dict("os.environ", {"GHASEDAK_SENDER_NUMBER": "30001234"}):
            result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["result"], "success")
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://api.ghasedaksms.com/v2/sms/send/simple",
        )
        self.assertEqual(request.get_method(), "POST")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertEqual(payload["sender"], ["30001234"])
        self.assertIn("123456", payload["message"][0])
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-api-key")
        self.assertEqual(headers["content-type"], "application/x-www-form-urlencoded")
        self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 7.0)

    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_rejection_is_not_treated_as_success(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "result": "error",
            "messageids": "401",
            "message": "provider rejected request",
        })
        with patch.dict("os.environ", {"GHASEDAK_SENDER_NUMBER": "30001234"}):
            with self.assertRaisesRegex(RuntimeError, "قاصدک ارسال پیامک را تأیید نکرد") as caught:
                send_ghasedak_single_sms(mobile="09123456789", code="123456")
        self.assertNotIn("09123456789", str(caught.exception))
        self.assertNotIn("123456", str(caught.exception))
        self.assertNotIn("test-api-key", str(caught.exception))

    @override_settings(GHASEDAK_API_KEY="")
    def test_missing_api_key_fails_closed(self):
        with patch.dict("os.environ", {"GHASEDAK_SENDER_NUMBER": "30001234"}):
            with self.assertRaises(ImproperlyConfigured):
                send_ghasedak_single_sms(mobile="09123456789", code="123456")

    def test_missing_sender_line_fails_closed(self):
        with patch.dict("os.environ", {"GHASEDAK_SENDER_NUMBER": ""}):
            with self.assertRaises(ImproperlyConfigured):
                send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @patch("apps.accounts.sms_backends.urlopen", side_effect=TimeoutError("network timeout"))
    def test_transport_failure_is_reported_without_sensitive_values(self, urlopen_mock):
        with patch.dict("os.environ", {"GHASEDAK_SENDER_NUMBER": "30001234"}):
            with self.assertRaisesRegex(RuntimeError, "ارتباط با وب‌سرویس ارسال تکی") as caught:
                send_ghasedak_single_sms(mobile="09123456789", code="123456")
        self.assertNotIn("123456", str(caught.exception))
        self.assertNotIn("09123456789", str(caught.exception))
