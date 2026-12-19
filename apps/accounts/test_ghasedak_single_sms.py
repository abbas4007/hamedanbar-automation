import json
from urllib.parse import parse_qs
from unittest.mock import Mock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_single_sms


@override_settings(
    DEBUG=True,
    SMS_DELIVERY_MODE="ghasedak",
    SMS_ADMIN_INBOX_CAPTURE_ENABLED=False,
    GHASEDAK_API_KEY="test-api-key",
    GHASEDAK_SENDER_NUMBER="30001234",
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
    def test_sends_login_code_using_previously_used_api_contract(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "result": "success",
            "messageids": 2387931,
            "message": "success",
        })

        result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["result"], "success")
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://api.ghasedak.me/v2/sms/send/simple",
        )
        self.assertEqual(request.get_method(), "POST")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertEqual(payload["linenumber"], ["30001234"])
        self.assertIn("123456", payload["message"][0])
        headers = {key.casefold(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-api-key")
        self.assertEqual(
            headers["content-type"],
            "application/x-www-form-urlencoded",
        )
        self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 7.0)

    @override_settings(GHASEDAK_SENDER_NUMBER="")
    @patch("apps.accounts.sms_backends.urlopen")
    def test_omits_sender_when_account_default_line_is_used(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "result": "success",
            "messageids": 2387931,
            "message": "success",
        })

        send_ghasedak_single_sms(mobile="09123456789", code="123456")

        request = urlopen_mock.call_args.args[0]
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertNotIn("linenumber", payload)

    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_rejection_is_not_reported_as_success(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "result": "error",
            "messageids": None,
            "message": "request rejected",
        })

        with self.assertRaisesRegex(RuntimeError, "قاصدک ارسال پیامک را تأیید نکرد"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")


    @patch("apps.accounts.sms_backends.urlopen")
    def test_accepts_nested_v2_success_even_when_message_id_is_below_1000(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "result": {"code": 200, "message": "success"},
            "items": [987],
        })

        result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["items"], [987])

    @override_settings(GHASEDAK_API_KEY="")
    def test_missing_api_key_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @patch("apps.accounts.sms_backends.urlopen", side_effect=TimeoutError("network timeout"))
    def test_transport_failure_does_not_expose_sensitive_values(self, urlopen_mock):
        with self.assertRaisesRegex(RuntimeError, "ارتباط با وب‌سرویس") as context:
            send_ghasedak_single_sms(mobile="09123456789", code="123456")
        self.assertNotIn("123456", str(context.exception))
        self.assertNotIn("09123456789", str(context.exception))
