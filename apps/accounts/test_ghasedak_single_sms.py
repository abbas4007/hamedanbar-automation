import json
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
    def test_sends_login_code_through_current_rest_api(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "Data": {"MessageId": "2387931"},
            "IsSuccess": True,
            "StatusCode": 200,
            "Message": "با موفقیت انجام شد",
        })

        result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertTrue(result["IsSuccess"])
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://gateway.ghasedak.me/rest/api/v1/WebService/SendSingleSMS",
        )
        self.assertEqual(request.get_method(), "POST")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["receptor"], "09123456789")
        self.assertEqual(payload["lineNumber"], "30001234")
        self.assertIn("123456", payload["message"])
        headers = {key.casefold(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-api-key")
        self.assertIn("application/json", headers["content-type"])
        self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 7.0)

    @override_settings(GHASEDAK_SENDER_NUMBER="")
    @patch("apps.accounts.sms_backends.urlopen")
    def test_uses_provider_priority_line_when_sender_not_configured(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "Data": {"MessageId": "2387931"},
            "IsSuccess": True,
            "StatusCode": 200,
            "Message": "OK",
        })

        send_ghasedak_single_sms(mobile="09123456789", code="123456")

        payload = json.loads(urlopen_mock.call_args.args[0].data.decode("utf-8"))
        self.assertNotIn("lineNumber", payload)

    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_ip_rejection_is_reported_without_secrets(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "Data": None,
            "IsSuccess": False,
            "StatusCode": 416,
            "Message": "IP address does not match allowed list",
        })

        with self.assertRaisesRegex(RuntimeError, "416") as caught:
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertIn("IP خروجی VPS", str(caught.exception))
        self.assertNotIn("09123456789", str(caught.exception))
        self.assertNotIn("123456", str(caught.exception))
        self.assertNotIn("test-api-key", str(caught.exception))

    @override_settings(GHASEDAK_API_KEY="")
    def test_missing_api_key_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @patch("apps.accounts.sms_backends.urlopen", side_effect=TimeoutError("network timeout"))
    def test_transport_failure_is_reported_without_sensitive_values(self, urlopen_mock):
        with self.assertRaisesRegex(RuntimeError, "ارتباط HTTPS") as caught:
            send_ghasedak_single_sms(mobile="09123456789", code="123456")
        self.assertNotIn("123456", str(caught.exception))
        self.assertNotIn("09123456789", str(caught.exception))
