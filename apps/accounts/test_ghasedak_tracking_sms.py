import json
from urllib.parse import parse_qs
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_tracking_sms


@override_settings(
    DEBUG=True,
    SMS_DELIVERY_MODE="ghasedak",
    SMS_ADMIN_INBOX_CAPTURE_ENABLED=False,
    GHASEDAK_API_KEY="test-api-key",
    GHASEDAK_SENDER_NUMBER="30001234",
    GHASEDAK_TIMEOUT=7,
)
class GhasedakTrackingSmsTests(SimpleTestCase):
    @patch("apps.accounts.sms_backends.urlopen")
    def test_tracking_sms_uses_same_transport_and_sender_parameter_as_otp(self, urlopen_mock):
        response = Mock()
        response.status = 200
        response.read.return_value = json.dumps({
            "result": "success",
            "messageids": 2387931,
            "message": "success",
        }).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        urlopen_mock.return_value = response

        result = send_ghasedak_tracking_sms(
            mobile="09123456789",
            tracking_code="OR-1405-000001",
            member_type="lawyer",
        )

        self.assertEqual(result, {"message_id": "2387931"})
        request = urlopen_mock.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.ghasedak.me/v2/sms/send/simple")
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(payload["receptor"], ["09123456789"])
        self.assertEqual(payload["linenumber"], ["30001234"])
        self.assertNotIn("sender", payload)
        self.assertIn("کد پیگیری: OR-1405-000001", payload["message"][0])
        headers = {key.casefold(): value for key, value in request.header_items()}
        self.assertEqual(headers["apikey"], "test-api-key")

    @patch("apps.accounts.sms_backends.urlopen")
    def test_tracking_rejection_sms_uses_same_transport(self, urlopen_mock):
        response = Mock()
        response.status = 200
        response.read.return_value = b'{"result":"success","messageids":2387931}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        urlopen_mock.return_value = response

        result = send_ghasedak_tracking_sms(
            mobile="09123456789",
            tracking_code="OR-1405-000002",
            member_type="trainee",
            rejection_reason="نقص مدارک",
        )

        self.assertEqual(result, {"message_id": "2387931"})
        payload = parse_qs(urlopen_mock.call_args.args[0].data.decode("utf-8"))
        self.assertIn("علت: نقص مدارک", payload["message"][0])
