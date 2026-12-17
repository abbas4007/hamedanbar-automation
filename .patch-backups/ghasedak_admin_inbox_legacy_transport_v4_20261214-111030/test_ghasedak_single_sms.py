import json
from unittest.mock import Mock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_single_sms


@override_settings(
    SMS_ADMIN_INBOX_CAPTURE_ENABLED=False, # HMB_GHASEDAK_CAPTURE_DISABLED_IN_SIMPLE_TEST_V3

    SMS_DELIVERY_MODE="ghasedak",
    # HMB_GHASEDAK_OTP_TEST_DELIVERY_MODE_V2

    GHASEDAK_API_KEY="test-api-key",
    GHASEDAK_OTP_TEMPLATE="hmdbareblagh_login_otp",
    GHASEDAK_TIMEOUT=7,
)
class GhasedakTemplateOtpBackendTests(SimpleTestCase):
    def _mock_response(self, body, status=200):
        response = Mock()
        response.status = status
        response.getcode.return_value = status
        response.read.return_value = json.dumps(body).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_login_code_through_official_template_otp_api(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "Data": {"Items": [{"MessageId": "2387931"}]},
            "IsSuccess": True,
            "StatusCode": 200,
            "Message": "با موفقیت انجام شد",
        })

        result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["message_id"], "2387931")
        self.assertTrue(result["accepted"])
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://gateway.ghasedak.me/rest/api/v1/WebService/SendOtpWithParams",
        )
        self.assertEqual(request.get_method(), "POST")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["receptors"][0]["mobile"], "09123456789")
        self.assertTrue(payload["receptors"][0]["clientReferenceId"])
        self.assertEqual(payload["templateName"], "hmdbareblagh_login_otp")
        self.assertEqual(payload["param1"], "123456")
        self.assertIs(payload["isVoice"], False)
        self.assertIs(payload["udh"], False)
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-api-key")
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(urlopen_mock.call_args.kwargs["timeout"], 7.0)

    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_rejection_is_reported_without_sensitive_values(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "Data": {},
            "IsSuccess": False,
            "StatusCode": 400,
            "Message": "invalid template",
        })
        with self.assertRaisesRegex(RuntimeError, "invalid template") as caught:
            send_ghasedak_single_sms(mobile="09123456789", code="123456")
        self.assertNotIn("09123456789", str(caught.exception))
        self.assertNotIn("123456", str(caught.exception))
        self.assertNotIn("test-api-key", str(caught.exception))

    @override_settings(GHASEDAK_API_KEY="")
    def test_requires_api_key(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(GHASEDAK_OTP_TEMPLATE="")
    def test_requires_template_name(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @patch(
        "apps.accounts.sms_backends.urlopen",
        side_effect=TimeoutError("network timeout"),
    )
    def test_transport_failure_is_reported(self, urlopen_mock):
        with self.assertRaisesRegex(RuntimeError, "ارتباط با وب‌سرویس OTP"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @patch("apps.accounts.sms_backends.urlopen")
    def test_missing_provider_message_id_is_not_treated_as_accepted(self, urlopen_mock):
        urlopen_mock.return_value = self._mock_response({
            "Data": {"Items": []},
            "IsSuccess": True,
            "StatusCode": 200,
            "Message": "با موفقیت انجام شد",
        })
        with self.assertRaisesRegex(RuntimeError, "شناسه پیامک"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")
