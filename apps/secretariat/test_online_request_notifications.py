from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from apps.secretariat import notification_signals, notification_services, online_request_notification_views
from apps.secretariat.models import OnlineRequestEvent


class SecretariatNotificationServiceTests(SimpleTestCase):
    @patch("apps.secretariat.notification_services.apps.get_model")
    @patch.object(notification_services.SecretariatNotification.objects, "get_or_create")
    @patch.object(notification_services.UnitAssignment.objects, "filter")
    def test_submitted_event_notifies_only_active_secretariat_assignments(
        self, assignments_filter, get_or_create, get_model
    ):
        recipient_query = MagicMock()
        recipient_query.values_list.return_value.distinct.return_value = [10, 20]
        assignments_filter.return_value = recipient_query
        get_model.return_value.objects.filter.return_value.values_list.return_value = []
        event = SimpleNamespace(
            pk=501,
            event_type=OnlineRequestEvent.Type.SUBMITTED,
            online_request=SimpleNamespace(
                pk=701,
                association_id=31,
                reference_code="REQ-1405-001",
                subject="گواهی اشتغال",
            ),
        )
        get_or_create.side_effect = [
            (SimpleNamespace(), True),
            (SimpleNamespace(), True),
        ]

        created = notification_services.notify_secretariat_online_request_event(event)

        self.assertEqual(created, 2)
        filter_kwargs = assignments_filter.call_args.kwargs
        self.assertEqual(filter_kwargs["membership__association_id"], 31)
        self.assertEqual(filter_kwargs["membership__status"], "active")
        self.assertTrue(filter_kwargs["membership__user__is_active"])
        self.assertEqual(filter_kwargs["unit__code__iexact"], "secretariat")
        self.assertEqual(filter_kwargs["unit__association_id"], 31)
        self.assertTrue(filter_kwargs["is_active"])
        self.assertEqual(get_or_create.call_count, 2)
        first_key = get_or_create.call_args_list[0].kwargs["dedupe_key"]
        second_key = get_or_create.call_args_list[1].kwargs["dedupe_key"]
        self.assertIn("event:501", first_key)
        self.assertNotEqual(first_key, second_key)
        self.assertEqual(
            get_or_create.call_args_list[0].kwargs["defaults"]["kind"],
            "request_submitted",
        )

    @patch("apps.secretariat.notification_services.apps.get_model")
    @patch.object(notification_services.SecretariatNotification.objects, "get_or_create")
    @patch.object(notification_services.UnitAssignment.objects, "filter")
    def test_correction_event_has_distinct_kind_and_event_based_dedupe(
        self, assignments_filter, get_or_create, get_model
    ):
        assignments_filter.return_value.values_list.return_value.distinct.return_value = [10]
        get_model.return_value.objects.filter.return_value.values_list.return_value = []
        get_or_create.return_value = (SimpleNamespace(), True)
        event = SimpleNamespace(
            pk=502,
            event_type=OnlineRequestEvent.Type.CORRECTION_SUBMITTED,
            online_request=SimpleNamespace(
                pk=701,
                association_id=31,
                reference_code="REQ-1405-001",
                subject="گواهی اشتغال",
            ),
        )

        created = notification_services.notify_secretariat_online_request_event(event)

        self.assertEqual(created, 1)
        defaults = get_or_create.call_args.kwargs["defaults"]
        self.assertEqual(defaults["kind"], "correction_submitted")
        self.assertIn("دوباره در صف دبیرخانه", defaults["message"])
        self.assertIn("event:502", get_or_create.call_args.kwargs["dedupe_key"])

    @patch.object(notification_services.UnitAssignment.objects, "filter")
    @patch.object(notification_services.SecretariatNotification.objects, "get_or_create")
    def test_unrelated_event_does_not_create_notification(self, get_or_create, assignments_filter):
        event = SimpleNamespace(
            pk=503,
            event_type=OnlineRequestEvent.Type.REVIEW_STARTED,
            online_request=SimpleNamespace(pk=701, association_id=31),
        )
        self.assertEqual(notification_services.notify_secretariat_online_request_event(event), 0)
        assignments_filter.assert_not_called()
        get_or_create.assert_not_called()


class SecretariatNotificationSignalTests(SimpleTestCase):
    @patch.object(notification_signals, "notify_secretariat_online_request_event")
    def test_signal_notifies_only_for_new_submission_events(self, notify):
        event = SimpleNamespace(event_type=OnlineRequestEvent.Type.SUBMITTED)
        notification_signals._online_request_event_saved(
            OnlineRequestEvent, event, created=True
        )
        notify.assert_called_once_with(event)

    @patch.object(notification_signals, "notify_secretariat_online_request_event")
    def test_signal_ignores_updates_and_other_event_types(self, notify):
        event = SimpleNamespace(event_type=OnlineRequestEvent.Type.REVIEW_STARTED)
        notification_signals._online_request_event_saved(
            OnlineRequestEvent, event, created=True
        )
        notification_signals._online_request_event_saved(
            OnlineRequestEvent, event, created=False
        )
        notify.assert_not_called()


class SecretariatNotificationScopeTests(SimpleTestCase):
    @patch.object(online_request_notification_views.SecretariatNotification.objects, "filter")
    @patch.object(online_request_notification_views, "_visible_requests")
    def test_notification_queryset_is_restricted_to_user_and_visible_requests(
        self, visible_requests, notifications_filter
    ):
        request_queryset = MagicMock()
        request_queryset.values.return_value = "visible-request-subquery"
        visible_requests.return_value = request_queryset
        notifications_filter.return_value.select_related.return_value = "scoped-notifications"
        user = SimpleNamespace(pk=77)

        result = online_request_notification_views._visible_notifications(user)

        self.assertEqual(result, "scoped-notifications")
        visible_requests.assert_called_once_with(user)
        kwargs = notifications_filter.call_args.kwargs
        self.assertEqual(kwargs["recipient_id"], 77)
        self.assertEqual(kwargs["online_request_id__in"], "visible-request-subquery")

    @patch.object(online_request_notification_views, "_visible_requests", side_effect=PermissionDenied)
    def test_notification_scope_does_not_bypass_secretariat_assignment(self, visible_requests):
        with self.assertRaises(PermissionDenied):
            online_request_notification_views._visible_notifications(SimpleNamespace(pk=77))
        visible_requests.assert_called_once()

    @patch.object(online_request_notification_views, "Paginator")
    @patch.object(online_request_notification_views, "render", return_value=HttpResponse("ok"))
    @patch.object(online_request_notification_views, "_visible_notifications")
    def test_list_uses_scoped_query_and_displays_unread_count(self, visible, render, paginator):
        request = RequestFactory().get("/secretariat/online-request-notifications/")
        request.user = SimpleNamespace(is_authenticated=True, pk=77)
        queryset = MagicMock()
        queryset.order_by.return_value = queryset
        queryset.filter.return_value.count.return_value = 3
        visible.return_value = queryset
        paginator.return_value.get_page.return_value = "page-object"

        response = online_request_notification_views.notifications_list.__wrapped__(request)

        self.assertEqual(response.status_code, 200)
        visible.assert_called_once_with(request.user)
        self.assertEqual(render.call_args.args[2]["unread_count"], 3)
        self.assertEqual(render.call_args.args[2]["page_obj"], "page-object")
