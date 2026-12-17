import base64
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .pwa_models import WebPushSubscription
from .pwa_notifications import (
    _active_internal_manager_user_ids,
    notify_delivery_event,
)
from .pwa_views import _valid_push_endpoint


class PWAEndpointTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="pwa-test-user", password="not-a-real-password")
        self.client.force_login(self.user)

    def test_manifest_is_available_and_installable(self):
        response = self.client.get(reverse("pwa_manifest"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("manifest+json", response["Content-Type"])
        data = response.json()
        self.assertEqual(data["scope"], "/")
        self.assertEqual(data["display"], "standalone")

    def test_service_worker_has_root_scope_and_does_not_cache_pages(self):
        response = self.client.get(reverse("pwa_service_worker"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("caches.open", response.content.decode("utf-8"))

    @override_settings(
        WEBPUSH_VAPID_PUBLIC_KEY="",
        WEBPUSH_VAPID_PRIVATE_KEY_PATH="",
        WEBPUSH_VAPID_SUBJECT="",
    )
    def test_config_does_not_enable_push_without_private_key_configuration(self):
        response = self.client.get(reverse("pwa_config"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"enabled": False, "publicKey": ""})

    def test_staff_notification_inbox_rejects_accounts_without_active_staff_membership(self):
        response = self.client.get(reverse("secretariat:staff_delivery_notifications"))
        self.assertEqual(response.status_code, 403)

    def test_subscription_is_saved_and_upserted_for_authenticated_user(self):
        endpoint = "https://fcm.googleapis.com/fcm/send/test-endpoint"
        p256dh = base64.urlsafe_b64encode(b"\x04" + (b"p" * 64)).rstrip(b"=").decode("ascii")
        auth = base64.urlsafe_b64encode(b"a" * 16).rstrip(b"=").decode("ascii")
        payload = {
            "endpoint": endpoint,
            "keys": {"p256dh": p256dh, "auth": auth},
        }
        url = reverse("pwa_subscribe")
        first = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(WebPushSubscription.objects.filter(user=self.user, endpoint=endpoint).count(), 1)

        updated_p256dh = base64.urlsafe_b64encode(b"\x04" + (b"q" * 64)).rstrip(b"=").decode("ascii")
        payload["keys"]["p256dh"] = updated_p256dh
        second = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(second.status_code, 200)
        subscription = WebPushSubscription.objects.get(endpoint=endpoint)
        self.assertEqual(subscription.p256dh, updated_p256dh)
        self.assertTrue(subscription.is_active)

    def test_subscription_endpoint_cannot_be_taken_over_by_another_user(self):
        endpoint = "https://fcm.googleapis.com/fcm/send/owned-by-first-user"
        original_p256dh = base64.urlsafe_b64encode(b"\x04" + (b"o" * 64)).rstrip(b"=").decode("ascii")
        auth = base64.urlsafe_b64encode(b"a" * 16).rstrip(b"=").decode("ascii")
        original = WebPushSubscription.objects.create(
            user=self.user, endpoint=endpoint, p256dh=original_p256dh, auth=auth
        )

        User = get_user_model()
        second_user = User.objects.create_user(
            username="pwa-second-user", password="another-not-real-password"
        )
        self.client.force_login(second_user)
        attacker_p256dh = base64.urlsafe_b64encode(b"\x04" + (b"x" * 64)).rstrip(b"=").decode("ascii")
        response = self.client.post(
            reverse("pwa_subscribe"),
            data=json.dumps({
                "endpoint": endpoint,
                "keys": {"p256dh": attacker_p256dh, "auth": auth},
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 409)
        original.refresh_from_db()
        self.assertEqual(original.user_id, self.user.pk)
        self.assertEqual(original.p256dh, original_p256dh)
        self.assertEqual(
            WebPushSubscription.objects.filter(endpoint=endpoint).count(), 1
        )

    def test_unsubscribe_from_another_user_does_not_disable_subscription(self):
        endpoint = "https://fcm.googleapis.com/fcm/send/owned-by-first-user-unsubscribe"
        subscription = WebPushSubscription.objects.create(
            user=self.user, endpoint=endpoint, p256dh="p256dh", auth="auth"
        )
        User = get_user_model()
        second_user = User.objects.create_user(
            username="pwa-unsubscribe-user", password="another-not-real-password"
        )
        self.client.force_login(second_user)

        response = self.client.post(
            reverse("pwa_unsubscribe"),
            data=json.dumps({"endpoint": endpoint}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        subscription.refresh_from_db()
        self.assertEqual(subscription.user_id, self.user.pk)
        self.assertTrue(subscription.is_active)

    def test_subscription_rejects_non_https_or_untrusted_endpoint(self):
        payload = {
            "endpoint": "https://attacker.example/push/endpoint",
            "keys": {"p256dh": "public", "auth": "auth"},
        }
        response = self.client.post(
            reverse("pwa_subscribe"), data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(WebPushSubscription.objects.count(), 0)

    def test_subscription_rejects_non_dictionary_keys_without_server_error(self):
        response = self.client.post(
            reverse("pwa_subscribe"),
            data=json.dumps({"endpoint": "https://fcm.googleapis.com/fcm/send/test", "keys": []}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(WebPushSubscription.objects.count(), 0)

    def test_push_endpoint_requires_exact_https_provider_host_and_default_port(self):
        self.assertTrue(_valid_push_endpoint("https://fcm.googleapis.com/fcm/send/example"))
        self.assertFalse(_valid_push_endpoint("http://fcm.googleapis.com/fcm/send/example"))
        self.assertFalse(_valid_push_endpoint("https://user@fcm.googleapis.com/fcm/send/example"))
        self.assertFalse(_valid_push_endpoint("https://fcm.googleapis.com:444/fcm/send/example"))
        self.assertFalse(_valid_push_endpoint("https://evil-fcm.googleapis.com/fcm/send/example"))

    def test_unsubscribe_only_changes_current_users_subscription(self):
        endpoint = "https://updates.push.services.mozilla.com/wpush/v2/example"
        subscription = WebPushSubscription.objects.create(
            user=self.user, endpoint=endpoint, p256dh="p256dh", auth="auth"
        )
        response = self.client.post(
            reverse("pwa_unsubscribe"),
            data=json.dumps({"endpoint": endpoint}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        subscription.refresh_from_db()
        self.assertFalse(subscription.is_active)


class InternalManagerNotificationRoleTests(SimpleTestCase):
    @patch("apps.secretariat.pwa_notifications.AssociationLeadershipAssignment.objects.filter")
    @patch("apps.secretariat.pwa_notifications.OrganizationalAppointment.objects.filter")
    def test_ended_new_appointment_history_prevents_legacy_role_revival(
        self, appointment_filter, legacy_filter
    ):
        history = Mock()
        history.exists.return_value = True
        active = Mock()
        history.filter.return_value = active
        active.values_list.return_value = [41]
        appointment_filter.return_value = history

        result = _active_internal_manager_user_ids(7)

        self.assertEqual(result, {41})
        legacy_filter.assert_not_called()
        appointment_filter.assert_called_once()

    @patch("apps.secretariat.pwa_notifications.AssociationLeadershipAssignment.objects.filter")
    @patch("apps.secretariat.pwa_notifications.OrganizationalAppointment.objects.filter")
    def test_legacy_fallback_is_used_only_without_new_appointment_history(
        self, appointment_filter, legacy_filter
    ):
        history = Mock()
        history.exists.return_value = False
        appointment_filter.return_value = history
        legacy_query = Mock()
        legacy_query.values_list.return_value.distinct.return_value = [52]
        legacy_filter.return_value = legacy_query

        result = _active_internal_manager_user_ids(7)

        self.assertEqual(result, {52})
        legacy_filter.assert_called_once()


class DeliveryEventNotificationTests(SimpleTestCase):
    @patch("apps.secretariat.pwa_notifications.StaffDeliveryNotification.objects.get_or_create")
    @patch("apps.secretariat.pwa_notifications.MemberProfile.objects.filter")
    @patch("apps.secretariat.pwa_notifications.StaffMembership.objects.filter")
    def test_direct_staff_recipient_gets_deduplicated_in_app_notification(
        self, membership_filter, member_filter, notification_get_or_create
    ):
        membership_query = Mock()
        membership_query.values_list.return_value.distinct.return_value = [101]
        membership_filter.return_value = membership_query
        member_filter.return_value.exists.return_value = False
        notification_get_or_create.return_value = (None, True)

        event = SimpleNamespace(
            pk=9001,
            event_type="assigned",
            actor_id=202,
            delivery=SimpleNamespace(
                pk=8001,
                recipient_user_id=101,
                recipient_unit_id=None,
                assigned_by_id=202,
                letter=SimpleNamespace(association_id=7, confidentiality="unit"),
            ),
        )

        created = notify_delivery_event(event)

        self.assertEqual(created, 1)
        notification_get_or_create.assert_called_once()
        self.assertEqual(
            notification_get_or_create.call_args.kwargs["dedupe_key"],
            "delivery-event:9001:user:101",
        )
        self.assertEqual(notification_get_or_create.call_args.kwargs["defaults"]["recipient_id"], 101)

    @patch("apps.secretariat.pwa_notifications._active_unit_user_ids", return_value={101})
    @patch("apps.secretariat.pwa_notifications.StaffDeliveryNotification.objects.get_or_create")
    @patch("apps.secretariat.pwa_notifications.MemberProfile.objects.filter")
    @patch("apps.secretariat.pwa_notifications.StaffMembership.objects.filter")
    def test_confidential_unit_event_does_not_add_sender_outside_allowed_scope(
        self, membership_filter, member_filter, notification_get_or_create, active_unit_users
    ):
        membership_query = Mock()
        membership_query.values_list.return_value.distinct.return_value = [101]
        membership_filter.return_value = membership_query
        member_filter.return_value.exists.return_value = False
        notification_get_or_create.return_value = (None, True)

        event = SimpleNamespace(
            pk=9002,
            event_type="note_added",
            actor_id=303,
            delivery=SimpleNamespace(
                pk=8002,
                recipient_user_id=None,
                recipient_unit_id=44,
                assigned_by_id=202,
                letter=SimpleNamespace(association_id=7, confidentiality="confidential"),
            ),
        )

        created = notify_delivery_event(event)

        self.assertEqual(created, 1)
        active_unit_users.assert_called_once_with(44, confidential=True)
        self.assertEqual(notification_get_or_create.call_args.kwargs["defaults"]["recipient_id"], 101)
        self.assertNotEqual(notification_get_or_create.call_args.kwargs["defaults"]["recipient_id"], 202)
