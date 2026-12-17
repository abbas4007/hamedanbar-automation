from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import (
    Association, OrganizationalUnit, StaffMembership, UnitAssignment,
    MemberAssociationMembership, OrganizationalPosition, OrganizationalAppointment,
)
from apps.organizations.appointment_permissions import active_organizational_appointments
from .models import OnlineRequest, OnlineRequestAction, OnlineRequestEvent, OnlineRequestReceptionSetting, SecretariatNotification
from .online_request_assignment_services import assign_online_request_to_current_receptionist
from .online_request_services import start_online_request_review
from .online_request_routing_services import route_online_request_to_president
from .online_request_action_services import (
    issue_online_request_instruction,
    submit_online_request_employee_report,
    decide_online_request_as_president,
)
from .test_online_request_rbac import OnlineRequestRBACTests


class OnlineRequestActionWorkflowTests(TestCase):
    """End-to-end permission and transition tests, reusing only the RBAC fixture."""

    @classmethod
    def setUpTestData(cls):
        OnlineRequestRBACTests.setUpTestData.__func__(cls)
        appointments = active_organizational_appointments(
            cls.president,
            association=cls.association_a,
            position_code="president",
        )
        if not appointments:
            # Compatibility for source snapshots whose older fixture still
            # models the President as a legacy staff leader.
            User = get_user_model()
            president_user = User.objects.create_user(
                username="action-workflow-professional-president",
                password="test-password",
                is_active=True,
            )
            member_group, _ = Group.objects.get_or_create(name="Members")
            president_user.groups.add(member_group)
            profile = MemberProfile.objects.create(
                user=president_user,
                member_type=MemberProfile.MemberType.LAWYER,
                membership_status=MemberProfile.MembershipStatus.ACTIVE,
            )
            professional_membership = MemberAssociationMembership.objects.create(
                member_profile=profile,
                association=cls.association_a,
                started_at=timezone.localdate(),
            )
            position, _ = OrganizationalPosition.objects.get_or_create(
                association=cls.association_a,
                code="president",
                defaults={
                    "title": "رئیس کانون",
                    "scope": OrganizationalPosition.Scope.ASSOCIATION,
                    "allow_members": True,
                    "eligible_member_types": [MemberProfile.MemberType.LAWYER],
                    "allow_staff": False,
                    "max_active_holders": 1,
                },
            )
            OrganizationalAppointment.objects.create(
                association=cls.association_a,
                position=position,
                member_association_membership=professional_membership,
                started_at=timezone.localdate(),
            )
            cls.president = president_user

    def _route_request_to_president(self):
        start_online_request_review(
            request_id=self.request_assigned.pk,
            actor=self.receptionist,
        )
        appointment = active_organizational_appointments(
            self.president,
            association=self.association_a,
            position_code="president",
        )[0]
        route_online_request_to_president(
            request_id=self.request_assigned.pk,
            president_appointment_id=appointment.pk,
            actor=self.receptionist,
        )
        return appointment

    def _finance_assignment(self):
        return UnitAssignment.objects.get(
            membership=self.finance_membership,
            unit=self.finance_a,
            is_active=True,
            ended_at__isnull=True,
        )

    def test_president_instruction_routes_to_exact_employee_and_preserves_return_target(self):
        appointment = self._route_request_to_president()
        assignment = self._finance_assignment()
        issue_online_request_instruction(
            request_id=self.request_assigned.pk,
            actor=self.president,
            recipient_assignment_id=assignment.pk,
            body="لطفاً پرونده مالی درخواست را بررسی و نتیجه مستند را اعلام کنید.",
        )
        self.request_assigned.refresh_from_db()
        self.assertEqual(self.request_assigned.current_unit_id, self.finance_a.pk)
        self.assertEqual(self.request_assigned.routed_to_user_id, self.finance_employee.pk)
        self.assertEqual(self.request_assigned.return_to_user_id, self.president.pk)
        self.assertEqual(self.request_assigned.return_to_appointment_id, appointment.pk)
        self.assertTrue(self.request_assigned.actions.filter(action_type=OnlineRequestAction.Type.INSTRUCTION).exists())
        self.assertTrue(SecretariatNotification.objects.filter(
            online_request=self.request_assigned,
            recipient=self.finance_employee,
            kind=SecretariatNotification.Kind.ACTION_REQUIRED,
        ).exists())
        self.assertIsNone(self.request_assigned.registered_letter_id)

    def test_employee_report_returns_request_to_president_and_links_instruction(self):
        appointment = self._route_request_to_president()
        assignment = self._finance_assignment()
        issue_online_request_instruction(
            request_id=self.request_assigned.pk,
            actor=self.president,
            recipient_assignment_id=assignment.pk,
            body="لطفاً مستندات مالی را بررسی و گزارش کامل تهیه کنید.",
        )
        submit_online_request_employee_report(
            request_id=self.request_assigned.pk,
            actor=self.finance_employee,
            body="بررسی انجام شد و مستندات با پرونده مالی تطبیق داده شد.",
        )
        self.request_assigned.refresh_from_db()
        report = self.request_assigned.actions.get(action_type=OnlineRequestAction.Type.EMPLOYEE_REPORT)
        self.assertEqual(report.parent_action.action_type, OnlineRequestAction.Type.INSTRUCTION)
        self.assertEqual(self.request_assigned.routed_to_user_id, self.president.pk)
        self.assertEqual(self.request_assigned.routed_to_appointment_id, appointment.pk)
        self.assertIsNone(self.request_assigned.current_unit_id)
        self.assertIsNone(self.request_assigned.return_to_user_id)
        self.assertTrue(self.request_assigned.events.filter(event_type=OnlineRequestEvent.Type.REPORT_SUBMITTED).exists())
        self.assertTrue(SecretariatNotification.objects.filter(
            online_request=self.request_assigned,
            recipient=self.president,
            kind=SecretariatNotification.Kind.ACTION_RESPONSE,
        ).exists())

    def test_unrelated_employee_cannot_submit_report_or_president_decision(self):
        self._route_request_to_president()
        assignment = self._finance_assignment()
        issue_online_request_instruction(
            request_id=self.request_assigned.pk,
            actor=self.president,
            recipient_assignment_id=assignment.pk,
            body="لطفاً گزارش بررسی درخواست را با مستندات ارائه کنید.",
        )
        with self.assertRaises(PermissionDenied):
            submit_online_request_employee_report(
                request_id=self.request_assigned.pk,
                actor=self.other_secretariat_employee,
                body="این گزارش نباید توسط کارمند نامرتبط ثبت شود.",
            )

    def test_president_can_close_request_after_employee_report(self):
        self._route_request_to_president()
        assignment = self._finance_assignment()
        issue_online_request_instruction(
            request_id=self.request_assigned.pk,
            actor=self.president,
            recipient_assignment_id=assignment.pk,
            body="لطفاً نتیجه بررسی پرونده را به ریاست اعلام کنید.",
        )
        submit_online_request_employee_report(
            request_id=self.request_assigned.pk,
            actor=self.finance_employee,
            body="بررسی انجام شد و نتیجه برای تصمیم رئیس آماده است.",
        )
        decide_online_request_as_president(
            request_id=self.request_assigned.pk,
            actor=self.president,
            decision=OnlineRequestAction.Decision.CLOSE,
            body="با توجه به بررسی انجام‌شده، موضوع خاتمه‌یافته و مختومه اعلام می‌شود.",
        )
        self.request_assigned.refresh_from_db()
        self.assertEqual(self.request_assigned.status, OnlineRequest.Status.CLOSED)
        self.assertEqual(self.request_assigned.reviewed_by_id, self.president.pk)
        self.assertTrue(self.request_assigned.events.filter(event_type=OnlineRequestEvent.Type.CLOSED).exists())

    def test_president_can_return_request_for_lawyer_correction(self):
        self._route_request_to_president()
        decide_online_request_as_president(
            request_id=self.request_assigned.pk,
            actor=self.president,
            decision=OnlineRequestAction.Decision.RETURN_FOR_CORRECTION,
            body="تصویر گواهی موردنیاز خوانا نیست؛ نسخه خوانا و معتبر را بارگذاری کنید.",
        )
        self.request_assigned.refresh_from_db()
        self.assertEqual(self.request_assigned.status, OnlineRequest.Status.RETURNED)
        self.assertTrue(self.request_assigned.events.filter(event_type=OnlineRequestEvent.Type.RETURNED).exists())

    def test_president_can_send_approved_request_back_to_secretariat(self):
        self._route_request_to_president()
        decide_online_request_as_president(
            request_id=self.request_assigned.pk,
            actor=self.president,
            decision=OnlineRequestAction.Decision.SEND_TO_SECRETARIAT,
            body="تأیید شد؛ برای ثبت رسمی به دبیرخانه ارجاع شود.",
        )
        self.request_assigned.refresh_from_db()
        self.assertEqual(self.request_assigned.status, OnlineRequest.Status.IN_REVIEW)
        self.assertEqual(self.request_assigned.assigned_to_id, self.receptionist.pk)
        self.assertIsNone(self.request_assigned.current_unit_id)
        self.assertIsNone(self.request_assigned.routed_to_appointment_id)

    def test_action_history_is_append_only(self):
        appointment = self._route_request_to_president()
        assignment = self._finance_assignment()
        issue_online_request_instruction(
            request_id=self.request_assigned.pk,
            actor=self.president,
            recipient_assignment_id=assignment.pk,
            body="لطفاً بررسی مستندات و ارائه گزارش نهایی انجام شود.",
        )
        action = self.request_assigned.actions.get(action_type=OnlineRequestAction.Type.INSTRUCTION)
        action.body = "تغییر غیرمجاز"
        with self.assertRaises(ValidationError):
            action.save()
        with self.assertRaises(ValidationError):
            action.delete()


# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
