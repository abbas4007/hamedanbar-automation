import json
from urllib.parse import parse_qs
from unittest.mock import Mock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_otp_sms


@override_settings(SMS_DELIVERY_MODE="ghasedak", 
    GHASEDAK_API_KEY="test-api-key",
    GHASEDAK_OTP_TEMPLATE="hmdbareblagh_login_otp",
    GHASEDAK_TIMEOUT=9,
)
class GhasedakOtpBackendTests(SimpleTestCase):
    def _mock_response(self, body, status=200):
        response = Mock()
        response.status = status
        response.getcode.return_value = status
        response.read.return_value = json.dumps(body).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_otp_with_legacy_verify_form_payload(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({"result": "success"})

        result = send_ghasedak_otp_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["result"], "success")
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://api.smsapp.ir/v2/send/verify",
        )
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertEqual(payload["type"], ["1"])
        self.assertEqual(payload["template"], ["hmdbareblagh_login_otp"])
        self.assertEqual(payload["param1"], ["123456"])
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-api-key")
        self.assertEqual(
            headers["content-type"],
            "application/x-www-form-urlencoded",
        )
        self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 9.0)

    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_rejection_is_not_reported_as_success(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({"result": "error"})
        with self.assertRaisesRegex(RuntimeError, "قاصدک"):
            send_ghasedak_otp_sms(mobile="09123456789", code="123456")

    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="")
    def test_missing_api_key_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_otp_sms(mobile="09123456789", code="123456")

    @patch(
        "apps.accounts.sms_backends.urlopen",
        side_effect=TimeoutError("network timeout"),
    )
    def test_network_failure_does_not_expose_sensitive_values(self, urlopen_mock):
        with self.assertRaises(RuntimeError) as context:
            send_ghasedak_otp_sms(mobile="09123456789", code="123456")
        self.assertNotIn("123456", str(context.exception))
        self.assertNotIn("09123456789", str(context.exception))
