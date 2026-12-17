from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from datetime import timedelta

from apps.secretariat import notification_signals, notification_services, online_request_notification_views
from apps.secretariat.models import OnlineRequestEvent, SecretariatNotification
from apps.organizations.appointment_models import OrganizationalAppointment, OrganizationalPosition
from apps.organizations.models import Association, StaffMembership
from apps.organizations.leadership_models import AssociationLeadershipAssignment

class SecretariatNotificationServiceTests(SimpleTestCase):


    @patch.object(notification_services, "_leadership_recipient_ids")
    @patch.object(notification_services, "_active_receptionist_ids")
    def test_unassigned_request_notifies_association_leadership(
            self,
            active_receptionist_ids,
            leadership_recipient_ids,
    ) :
        active_receptionist_ids.return_value = set()
        leadership_recipient_ids.return_value = {30, 31}

        event = SimpleNamespace(
            pk = 504,
            event_type = OnlineRequestEvent.Type.SUBMITTED,
            online_request = SimpleNamespace(
                pk = 701,
                association_id = 31,
                assigned_to_id = None,
                reference_code = "REQ-1405-001",
                subject = "درخواست آزمایشی",
            ),
        )

        with patch.object(
                notification_services.SecretariatNotification.objects,
                "get_or_create",
                return_value = (SimpleNamespace(), True),
        ) as get_or_create :
            created = notification_services.notify_secretariat_online_request_event(
                event
            )

        self.assertEqual(created, 2)
        leadership_recipient_ids.assert_called_once_with(31)
        self.assertEqual(get_or_create.call_count, 2)

    def test_submitted_event_notifies_only_current_receptionist(self) :
        event = SimpleNamespace(
            pk = 501,
            event_type = OnlineRequestEvent.Type.SUBMITTED,
            online_request = SimpleNamespace(
                pk = 701,
                association_id = 31,
                assigned_to_id = 10,
                reference_code = "REQ-1405-001",
                subject = "گواهی اشتغال",
            ),
        )

        with (
            patch.object(
                notification_services,
                "_active_receptionist_ids",
                return_value = {10},
            ) as active_receptionist,
            patch.object(
                notification_services,
                "_leadership_recipient_ids",
            ) as leadership,
            patch.object(
                notification_services.SecretariatNotification.objects,
                "get_or_create",
                return_value = (SimpleNamespace(), True),
            ) as get_or_create,
        ) :
            created = notification_services.notify_secretariat_online_request_event(
                event
            )

        self.assertEqual(created, 1)
        active_receptionist.assert_called_once_with(event.online_request)
        leadership.assert_not_called()
        get_or_create.assert_called_once()

        kwargs = get_or_create.call_args.kwargs
        self.assertEqual(kwargs["defaults"]["recipient_id"], 10)
        self.assertEqual(kwargs["defaults"]["kind"], "request_submitted")
        self.assertIn("event:501", kwargs["dedupe_key"])

    def test_correction_event_notifies_current_receptionist(self) :
        event = SimpleNamespace(
            pk = 502,
            event_type = OnlineRequestEvent.Type.CORRECTION_SUBMITTED,
            online_request = SimpleNamespace(
                pk = 701,
                association_id = 31,
                assigned_to_id = 10,
                reference_code = "REQ-1405-001",
                subject = "گواهی اشتغال",
            ),
        )

        with (
            patch.object(
                notification_services,
                "_active_receptionist_ids",
                return_value = {10},
            ) as active_receptionist,
            patch.object(
                notification_services,
                "_leadership_recipient_ids",
            ) as leadership,
            patch.object(
                notification_services.SecretariatNotification.objects,
                "get_or_create",
                return_value = (SimpleNamespace(), True),
            ) as get_or_create,
        ) :
            created = notification_services.notify_secretariat_online_request_event(
                event
            )

        self.assertEqual(created, 1)
        active_receptionist.assert_called_once_with(event.online_request)
        leadership.assert_not_called()
        get_or_create.assert_called_once()

        defaults = get_or_create.call_args.kwargs["defaults"]

        self.assertEqual(defaults["recipient_id"], 10)
        self.assertEqual(defaults["kind"], "correction_submitted")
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


class SecretariatNotificationLeadershipSourceTests(TestCase):
    """Exercise modern appointment history and legacy fallback against PostgreSQL."""

    def setUp(self):
        self.today = timezone.localdate()
        self.association = Association.objects.create(
            name="کانون آزمایشی اعلان", code="TEST-NOTIFICATION-LEADERS"
        )
        self.employee_group, _ = Group.objects.get_or_create(name="Employees")
        User = get_user_model()
        self.user = User.objects.create_user(
            username="notification-leadership-test",
            password="test-password",
            is_active=True,
        )
        self.user.groups.add(self.employee_group)
        self.membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=self.today - timedelta(days=90),
        )
        self.position = OrganizationalPosition.objects.create(
            association=self.association,
            code=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            title="مدیر داخلی آزمایشی",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            allow_members=False,
            eligible_member_types=[],
            allow_staff=True,
        )

    def _create_legacy_manager(self):
        return AssociationLeadershipAssignment.objects.create(
            association=self.association,
            membership=self.membership,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            started_at=self.today - timedelta(days=30),
        )

    # HMB_ONLINE_REQUEST_NOTIFICATION_LEGACY_APPOINTMENT_FIX_V1: preserve legacy-row coverage without weakening the model policy.
    # HMB_ONLINE_REQUEST_NOTIFICATION_LEGACY_APPOINTMENT_FIX_V2: raw legacy inserts explicitly set auto_now_add timestamps.
    def test_ended_new_appointment_history_does_not_revive_legacy_manager(self):
        # Any modern history for this role suppresses the legacy source,
        # even if the modern appointment has ended and no current assignee exists.
        legacy_appointment = OrganizationalAppointment(
            association=self.association,
            position=self.position,
            staff_membership=self.membership,
            started_at=self.today - timedelta(days=30),
            ended_at=self.today - timedelta(days=1),
            position_title_snapshot=self.position.title,
            created_at=timezone.now(),
        )
        # Simulate a row created before the member-only appointment policy.
        # New staff appointments must continue to be rejected by model.clean().
        legacy_appointment.save_base(raw=True, force_insert=True)
        self._create_legacy_manager()

        result = notification_services._leadership_recipient_ids(
            self.association.pk
        )

        self.assertEqual(result, set())

    def test_legacy_role_is_used_only_when_that_role_has_no_new_history(self):
        self._create_legacy_manager()

        result = notification_services._leadership_recipient_ids(
            self.association.pk
        )

        self.assertEqual(result, {self.user.pk})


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

    def test_notification_queryset_is_restricted_to_user_and_visible_requests(self) :
        request_queryset = MagicMock()
        request_queryset.values.return_value = [701]

        user = SimpleNamespace(pk = 77)

        with patch.object(
                online_request_notification_views,
                "_visible_requests",
                return_value = request_queryset,
        ) as visible_requests :
            result = online_request_notification_views._visible_notifications(user)

        self.assertEqual(result.model, SecretariatNotification)
        visible_requests.assert_called_once_with(user)

        sql, params = result.query.sql_with_params()

        self.assertIn("recipient_id", sql)
        self.assertIn("online_request_id", sql)
        self.assertIn(77, params)
        self.assertIn(701, params)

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
