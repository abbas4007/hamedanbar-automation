import os
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.accounts.sms_backends import send_ghasedak_single_sms


class GhasedakSingleSmsBackendTests(SimpleTestCase):
    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="test-api-key", GHASEDAK_TIMEOUT=7)
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_from_association_line(self, mocked_urlopen):
        response = MagicMock()
        response.status = 200
        response.read.return_value = b'{"result":"success","messageids":11509774}'
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        result = send_ghasedak_single_sms(mobile="09123456789", code="123456")

        self.assertEqual(result["messageids"], 11509774)
        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.ghasedaksms.com/v2/sms/send/simple")
        self.assertEqual(request.get_method(), "POST")
        body = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(body["sender"], ["100022029"])
        self.assertEqual(body["receptor"], ["09123456789"])
        self.assertIn("123456", body["message"][0])
        self.assertTrue(body["message"][0].endswith("لغو11"))
        self.assertEqual(request.get_header("Apikey"), "test-api-key")
        self.assertNotIn("template", body)
        self.assertNotIn("param1", body)

    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="test-api-key")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    @patch("apps.accounts.sms_backends.urlopen")
    def test_provider_error_is_not_success(self, mocked_urlopen):
        response = MagicMock()
        response.status = 200
        response.read.return_value = b'{"result":"error","messageids":7,"message":"invalid sender"}'
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        with self.assertRaisesRegex(RuntimeError, "invalid sender"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="test-api-key")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": ""}, clear=False)
    def test_requires_sender_number(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    def test_requires_api_key(self):
        with self.assertRaises(ImproperlyConfigured):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")

    @override_settings(SMS_DELIVERY_MODE="ghasedak", GHASEDAK_API_KEY="test-api-key")
    @patch.dict(os.environ, {"GHASEDAK_SENDER_NUMBER": "100022029"}, clear=False)
    @patch("apps.accounts.sms_backends.urlopen", side_effect=TimeoutError("timeout"))
    def test_transport_failure_is_reported(self, mocked_urlopen):
        with self.assertRaisesRegex(RuntimeError, "ارتباط با وب‌سرویس"):
            send_ghasedak_single_sms(mobile="09123456789", code="123456")
