from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from apps.secretariat import online_request_dashboard_views as dashboard_views
from apps.secretariat.models import OnlineRequest


class OnlineRequestDashboardTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _request(self, authenticated=True):
        request = self.factory.get("/secretariat/online-requests/dashboard/")
        request.user = SimpleNamespace(is_authenticated=authenticated, is_active=True)
        return request

    @patch.object(dashboard_views, "_latest_event_time", return_value=None)
    @patch.object(dashboard_views, "render", return_value=HttpResponse("ok"))
    @patch.object(dashboard_views, "_visible_requests")
    def test_dashboard_uses_secretariat_scoped_queryset_and_builds_status_metrics(
        self, visible_requests, render, latest_event_time
    ):
        queryset = MagicMock(name="secretariat_scoped_queryset")
        queryset.count.return_value = 10
        queryset.order_by.return_value.values.return_value.annotate.return_value = [
            {"status": OnlineRequest.Status.SUBMITTED, "total": 3},
            {"status": OnlineRequest.Status.IN_REVIEW, "total": 2},
            {"status": OnlineRequest.Status.RETURNED, "total": 1},
            {"status": OnlineRequest.Status.REGISTERED, "total": 3},
            {"status": OnlineRequest.Status.REJECTED, "total": 1},
        ]
        queryset.order_by.return_value.__getitem__.return_value = ["recent request"]

        # Keep each filter branch independent. Reusing one MagicMock for all
        # filter() calls makes chained annotate()/order_by()/count() results
        # leak between the daily, staff queue, and lawyer queue calculations.
        today_queryset = MagicMock(name="today_queryset")
        today_queryset.count.return_value = 4

        seven_days_queryset = MagicMock(name="seven_days_queryset")
        seven_days_queryset.count.return_value = 7

        staff_queryset = MagicMock(name="staff_waiting_queryset")
        staff_annotated_queryset = MagicMock(name="staff_annotated_queryset")
        staff_ordered_queryset = MagicMock(name="staff_ordered_queryset")
        staff_queryset.annotate.return_value = staff_annotated_queryset
        staff_annotated_queryset.order_by.return_value = staff_ordered_queryset
        staff_ordered_queryset.count.return_value = 2
        staff_ordered_queryset.__getitem__.return_value = ["oldest staff request"]

        lawyer_queryset = MagicMock(name="lawyer_waiting_queryset")
        lawyer_annotated_queryset = MagicMock(name="lawyer_annotated_queryset")
        lawyer_ordered_queryset = MagicMock(name="lawyer_ordered_queryset")
        lawyer_queryset.annotate.return_value = lawyer_annotated_queryset
        lawyer_annotated_queryset.order_by.return_value = lawyer_ordered_queryset
        lawyer_ordered_queryset.count.return_value = 1
        lawyer_ordered_queryset.__getitem__.return_value = ["oldest lawyer request"]

        queryset.filter.side_effect = [
            today_queryset,
            seven_days_queryset,
            staff_queryset,
            lawyer_queryset,
        ]
        visible_requests.return_value = queryset

        response = dashboard_views.online_request_dashboard(self._request())

        self.assertEqual(response.status_code, 200)
        visible_requests.assert_called_once()
        self.assertTrue(visible_requests.call_args.args[0].is_active)
        self.assertEqual(render.call_args.args[1], "secretariat/online_request_dashboard.html")

        context = render.call_args.args[2]
        self.assertEqual(context["total_count"], 10)
        self.assertEqual(context["today_count"], 4)
        self.assertEqual(context["last_seven_days_count"], 7)
        self.assertEqual(context["staff_waiting_count"], 2)
        self.assertEqual(context["lawyer_waiting_count"], 1)
        self.assertEqual(context["oldest_staff_waiting"], ["oldest staff request"])
        self.assertEqual(context["oldest_lawyer_waiting"], ["oldest lawyer request"])
        self.assertEqual(context["recent_requests"], ["recent request"])

        rows = {row["value"]: row for row in context["status_rows"]}
        self.assertEqual(rows[OnlineRequest.Status.SUBMITTED]["count"], 3)
        self.assertEqual(rows[OnlineRequest.Status.RETURNED]["percent"], 10.0)
        self.assertEqual(latest_event_time.call_count, 2)
        staff_queryset.annotate.assert_called_once()
        lawyer_queryset.annotate.assert_called_once()
        staff_annotated_queryset.order_by.assert_called_once_with("queue_entered_at", "pk")
        lawyer_annotated_queryset.order_by.assert_called_once_with("queue_entered_at", "pk")

    @patch.object(dashboard_views, "_visible_requests", side_effect=PermissionDenied)
    def test_dashboard_does_not_bypass_secretariat_assignment_scope(self, visible_requests):
        with self.assertRaises(PermissionDenied):
            dashboard_views.online_request_dashboard(self._request())
        visible_requests.assert_called_once()

    def test_anonymous_user_is_redirected_to_login(self):
        response = dashboard_views.online_request_dashboard(self._request(authenticated=False))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
