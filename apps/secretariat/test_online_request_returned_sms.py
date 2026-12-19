from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs
import json

from django.test import SimpleTestCase, override_settings

from apps.members import notification_services as member_notification_services
from apps.secretariat.online_request_returned_sms_services import (
    ensure_online_request_returned_sms_outbox,
)
from apps.secretariat.online_request_returned_sms_outbox_models import (
    OnlineRequestReturnedSMSOutbox,
)


class ReturnedRequestMemberNotificationTests(SimpleTestCase):
    def test_returned_status_creates_member_notification(self):
        online_request = SimpleNamespace(
            pk=41,
            status="returned",
            Status=SimpleNamespace(
                IN_REVIEW="in_review",
                REGISTERED="registered",
                REJECTED="rejected",
                RETURNED="returned",
            ),
            subject="تمدید پروانه",
            reference_code="OR-TEST-41",
            member_profile=SimpleNamespace(user_id=91),
        )
        return_event = SimpleNamespace(pk=501)
        saved_notification = object()
        with patch.object(
            member_notification_services.MemberNotification.objects,
            "get_or_create",
            return_value=(saved_notification, True),
        ) as get_or_create:
            result = member_notification_services.notify_online_request_status(
                online_request, event=return_event
            )

        self.assertIs(result, saved_notification)
        self.assertEqual(get_or_create.call_args.kwargs["dedupe_key"], "online-request:41:returned:501")
        defaults = get_or_create.call_args.kwargs["defaults"]
        self.assertEqual(defaults["recipient_id"], 91)
        self.assertEqual(defaults["kind"], "request_returned")
        self.assertIn("رفع نقص", defaults["title"])
        self.assertEqual(defaults["online_request"], online_request)


class ReturnedSmsOutboxServiceTests(SimpleTestCase):
    def test_creates_outbox_and_defers_enqueue_until_commit(self):
        user = SimpleNamespace(mobile="09121112233")
        profile = SimpleNamespace(user=user, member_type="lawyer")
        online_request = SimpleNamespace(pk=51, member_profile=profile, reference_code="OR-TEST-51")
        event = SimpleNamespace(pk=72, online_request_id=51, event_type="returned")
        outbox = SimpleNamespace(pk=88, status=OnlineRequestReturnedSMSOutbox.Status.PENDING)

        with (
            patch.object(
                OnlineRequestReturnedSMSOutbox.objects,
                "get_or_create",
                return_value=(outbox, True),
            ) as get_or_create,
            patch("apps.secretariat.online_request_returned_sms_services.transaction.on_commit") as on_commit,
        ):
            result = ensure_online_request_returned_sms_outbox(
                online_request=online_request,
                event=event,
            )

        self.assertIs(result, outbox)
        self.assertEqual(get_or_create.call_args.kwargs["return_event"], event)
        defaults = get_or_create.call_args.kwargs["defaults"]
        self.assertEqual(defaults["tracking_code"], "OR-TEST-51")
        self.assertEqual(defaults["member_type"], "lawyer")
        self.assertEqual(defaults["destination_mobile"], "09121112233")
        on_commit.assert_called_once()
        self.assertTrue(on_commit.call_args.kwargs.get("robust"))

    def test_non_return_event_does_not_create_sms(self):
        online_request = SimpleNamespace(pk=52)
        event = SimpleNamespace(event_type="submitted", online_request_id=52)
        with patch.object(OnlineRequestReturnedSMSOutbox.objects, "get_or_create") as get_or_create:
            result = ensure_online_request_returned_sms_outbox(
                online_request=online_request,
                event=event,
            )
        self.assertIsNone(result)
        get_or_create.assert_not_called()


@override_settings(SMS_DELIVERY_MODE="ghasedak")
class ReturnedSmsBackendTests(SimpleTestCase):
    @override_settings(
        GHASEDAK_API_KEY="test-api-key",
        GHASEDAK_SENDER_NUMBER="1000",
        GHASEDAK_TIMEOUT=10,
    )
        @patch("apps.accounts.sms_backends.urlopen")
    def test_sends_short_return_message_with_v2_contract(self, mock_urlopen):
        from apps.accounts.sms_backends import send_ghasedak_returned_sms

        response = mock_urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"result":"success","messageids":"987654","message":"OK"}'

        result = send_ghasedak_returned_sms(
            mobile="09121112233",
            tracking_code="OR-1405-000051",
            member_type="lawyer",
        )

        self.assertEqual(result, {"message_id": "987654"})
        request = mock_urlopen.call_args.args[0]
        payload = parse_qs(request.data.decode("utf-8"))
        message = payload["message"][0]
        self.assertIn("وکیل محترم", message)
        self.assertIn("برای رفع نقص عودت شد", message)
        self.assertIn("OR-1405-000051", message)
        self.assertIn("لغو11", message)
        self.assertEqual(payload["receptor"], ["09121112233"])
        self.assertEqual(request.full_url, "https://api.ghasedak.me/v2/sms/send/simple")
        self.assertEqual(payload["linenumber"], ["1000"])
        self.assertNotIn("sender", payload)
        self.assertEqual(request.headers.get("Apikey"), "test-api-key")
        mock_urlopen.assert_called_once()

    def test_invalid_member_type_is_rejected_before_provider_call(self):
        from apps.accounts.sms_backends import send_ghasedak_returned_sms

        with self.assertRaises(ValueError):
            send_ghasedak_returned_sms(
                mobile="09121112233",
                tracking_code="OR-TEST",
                member_type="staff",
            )
