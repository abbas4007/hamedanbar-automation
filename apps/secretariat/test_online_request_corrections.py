from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.secretariat import online_request_correction_services as correction_services
from apps.secretariat.models import OnlineRequest, OnlineRequestEvent


class OnlineRequestCorrectionServiceTests(TestCase):
    def _mock_request_manager(self, online_request):
        manager_patch = patch.object(
            correction_services.OnlineRequest.objects,
            "select_for_update",
        )
        select_for_update = manager_patch.start()
        select_for_update.return_value.select_related.return_value.get.return_value = online_request
        self.addCleanup(manager_patch.stop)
        return select_for_update

    def _online_request(self, status):
        return SimpleNamespace(
            pk=701,
            association_id=11,
            member_profile_id=31,
            status=status,
            decision_note="",
            reviewed_by=None,
            reviewed_at=None,
            attachments=MagicMock(),
            save=MagicMock(),
        )

    def test_secretariat_can_return_in_review_request_with_reason(self):
        online_request = self._online_request(OnlineRequest.Status.IN_REVIEW)
        self._mock_request_manager(online_request)

        with (
            patch.object(correction_services, "_require_secretariat_assignment"),
            patch.object(correction_services, "_record_event") as record_event,
            patch.object(correction_services, "notify_online_request_status"),
        ):
            result = correction_services.return_online_request_for_correction(
                request_id=online_request.pk,
                actor=SimpleNamespace(is_active=True),
                reason="لطفاً تصویر پروانه و توضیح بند دوم را تکمیل کنید.",
            )

        self.assertIs(result, online_request)
        self.assertEqual(online_request.status, OnlineRequest.Status.RETURNED)
        self.assertEqual(online_request.decision_note, "لطفاً تصویر پروانه و توضیح بند دوم را تکمیل کنید.")
        record_event.assert_called_once()
        self.assertEqual(
            record_event.call_args.kwargs["event_type"],
            OnlineRequestEvent.Type.RETURNED,
        )

    def test_return_requires_request_to_be_in_review(self):
        online_request = self._online_request(OnlineRequest.Status.SUBMITTED)
        self._mock_request_manager(online_request)

        with patch.object(correction_services, "_require_secretariat_assignment"):
            with self.assertRaises(ValidationError):
                correction_services.return_online_request_for_correction(
                    request_id=online_request.pk,
                    actor=SimpleNamespace(is_active=True),
                    reason="لطفاً مدرک تکمیلی ارسال شود.",
                )

        online_request.save.assert_not_called()

    def test_lawyer_can_resubmit_correction_on_same_request(self):
        online_request = self._online_request(OnlineRequest.Status.RETURNED)
        online_request.attachments.all.return_value = []
        self._mock_request_manager(online_request)
        actor = SimpleNamespace(
            pk=41,
            is_active=True,
            groups=MagicMock(),
        )
        actor.groups.filter.return_value.exists.return_value = True
        profile = SimpleNamespace(pk=31, user_id=41)

        with (
            patch.object(correction_services, "_record_event") as record_event,
            patch.object(correction_services, "notify_online_request_status"),
            patch(
                "apps.secretariat.online_request_assignment_services."
                "assign_online_request_to_current_receptionist"
            ) as assign_receptionist,
        ) :
            result = correction_services.submit_online_request_correction(
                request_id=online_request.pk,
                member_profile=profile,
                actor=actor,
                response_text="مدرک تکمیلی طبق درخواست دبیرخانه پیوست شد.",
                files=[],
            )

        self.assertIs(result, online_request)
        assign_receptionist.assert_called_once_with(
            online_request,
            actor=actor,
        )
        self.assertEqual(online_request.status, OnlineRequest.Status.SUBMITTED)
        self.assertIsNone(online_request.reviewed_by)
        self.assertIsNone(online_request.reviewed_at)
        record_event.assert_called_once()
        self.assertEqual(
            record_event.call_args.kwargs["event_type"],
            OnlineRequestEvent.Type.CORRECTION_SUBMITTED,
        )

    def test_correction_response_is_required(self):
        online_request = self._online_request(OnlineRequest.Status.RETURNED)
        online_request.attachments.all.return_value = []
        self._mock_request_manager(online_request)
        actor = SimpleNamespace(pk=41, is_active=True, groups=MagicMock())
        actor.groups.filter.return_value.exists.return_value = True
        profile = SimpleNamespace(pk=31, user_id=41)

        with self.assertRaises(ValidationError):
            correction_services.submit_online_request_correction(
                request_id=online_request.pk,
                member_profile=profile,
                actor=actor,
                response_text="نه",
                files=[],
            )

        online_request.save.assert_not_called()
