from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .models import Delivery, DeliveryEvent, Letter, OnlineRequest, OnlineRequestAttachment
from .workflow_forms import WorkflowStageForm, WorkflowStageFormSet
from .workflow_models import WorkflowActionLog, WorkflowDefinition, WorkflowRun, WorkflowStage, WorkflowVersion
from .workflow_runtime_views import WorkflowRuntimeActionForm
from .workflow_services import (
    perform_workflow_action,
    workflow_delivery_ids_for_user,
    publish_workflow_version,
    start_letter_workflow_if_configured,
)
from .online_request_services import record_online_request_attachment_download
from .online_request_views import _visible_requests
from .views import _get_visible_delivery
from .access import can_access_online_requests, can_process_online_request, can_view_online_request

User = get_user_model()


class PresidentRequestWorkflowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="pres-flow-admin", email="pres-flow-admin@example.test",
            password="Strong-Test-Password-123!",
        )
        self.association = Association.objects.create(
            name="کانون آزمون دستور ریاست", code="pres-flow-test", is_active=True,
        )
        self.intake_unit = OrganizationalUnit.objects.create(
            association=self.association, name="دبیرخانه", code="secretariat", is_active=True,
        )
        self.destination_unit = OrganizationalUnit.objects.create(
            association=self.association, name="واحد بررسی", code="review", is_active=True,
        )
        self.other_unit = OrganizationalUnit.objects.create(
            association=self.association, name="واحد مالی", code="finance", is_active=True,
        )
        self.president = User.objects.create_user(
            username="pres-flow-president", password="Strong-Test-Password-123!",
        )
        self.president_profile = MemberProfile.objects.create(
            user=self.president,
            first_name="رئیس",
            last_name="آزمایشی",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        self.member_membership = MemberAssociationMembership.objects.create(
            member_profile=self.president_profile,
            association=self.association,
            started_at=timezone.localdate(),
        )
        self.president_position = OrganizationalPosition.objects.create(
            association=self.association,
            code="president",
            title="رئیس کانون",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=1,
            allow_members=True,
            eligible_member_types=[MemberProfile.MemberType.LAWYER],
            allow_staff=True,
        )
        self.appointment = OrganizationalAppointment.objects.create(
            association=self.association,
            position=self.president_position,
            member_association_membership=self.member_membership,
            started_at=timezone.localdate(),
        )
        self.staff = User.objects.create_user(
            username="pres-flow-reviewer", password="Strong-Test-Password-123!",
        )
        employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.staff.groups.add(employee_group)
        self.staff_membership = StaffMembership.objects.create(
            user=self.staff, association=self.association,
            employee_number="PRES-001", status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=self.staff_membership, unit=self.destination_unit,
            role=UnitAssignment.Role.STAFF, is_active=True,
        )
        self.wrong_staff = User.objects.create_user(
            username="pres-flow-wrong-unit", password="Strong-Test-Password-123!",
        )
        self.wrong_staff.groups.add(employee_group)
        self.wrong_membership = StaffMembership.objects.create(
            user=self.wrong_staff, association=self.association,
            employee_number="PRES-002", status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=self.wrong_membership, unit=self.other_unit,
            role=UnitAssignment.Role.STAFF, is_active=True,
        )

    def _create_president_workflow(self, *, actions=None, delegation_unit=None):
        definition = WorkflowDefinition.objects.create(
            association=self.association,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش دستور رئیس کانون",
            selection_key="president-delegation-test",
            is_default=False,
            created_by=self.admin,
        )
        version = WorkflowVersion.objects.create(
            definition=definition,
            version_number=1,
            status=WorkflowVersion.Status.DRAFT,
            created_by=self.admin,
            change_note="آزمون واگذاری ریاست",
        )
        stage = WorkflowStage.objects.create(
            version=version,
            position=1,
            name="دستور رئیس کانون",
            assignee_role=WorkflowStage.AssigneeRole.PRESIDENT,
            delegation_unit=delegation_unit,
            allowed_actions=actions or [
                WorkflowStage.Action.DELEGATE,
                WorkflowStage.Action.APPROVE,
                WorkflowStage.Action.REJECT,
            ],
        )
        publish_workflow_version(
            definition_id=definition.pk, version_id=version.pk, actor=self.admin,
        )
        return definition, version, stage

    def _start_letter(self, *, requester_profile=None):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number=f"PRES-{Letter.objects.count()+1:04d}",
            subject="درخواست انتقالی برای بررسی",
            sender_name="وکیل متقاضی",
            created_by=self.admin,
            registered_by=self.admin,
        )
        initial = Delivery.objects.create(
            letter=letter, recipient_unit=self.intake_unit, assigned_by=self.admin,
        )
        run = start_letter_workflow_if_configured(
            letter=letter, actor=self.admin,
            workflow_key="president-delegation-test", delivery=initial,
        )
        if requester_profile is not None:
            request = OnlineRequest.objects.create(
                association=self.association,
                member_profile=requester_profile,
                subject="درخواست انتقالی",
                body_html="<p>درخواست آزمایشی</p>",
                status=OnlineRequest.Status.REGISTERED,
                registered_letter=letter,
            )
            return letter, run, run.current_delivery, request
        return letter, run, run.current_delivery, None

    def test_member_president_can_view_own_association_queue_read_only(self):
        other_user = User.objects.create_user(username="pres-flow-other-member", password="Strong-Test-Password-123!")
        other_profile = MemberProfile.objects.create(
            user=other_user, first_name="عضو", last_name="دیگر",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        other_request = OnlineRequest.objects.create(
            association=self.association, member_profile=other_profile,
            subject="درخواست وکیل دیگر", body_html="<p>متن</p>",
        )
        own_request = OnlineRequest.objects.create(
            association=self.association, member_profile=self.president_profile,
            subject="درخواست شخصی رئیس", body_html="<p>متن</p>",
        )
        other_association = Association.objects.create(
            name="کانون خارج از محدوده", code="pres-flow-outside", is_active=True,
        )
        outside_profile = MemberProfile.objects.create(
            user=User.objects.create_user(username="pres-flow-outside-member"),
            first_name="عضو", last_name="کانون دیگر",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        outside_request = OnlineRequest.objects.create(
            association=other_association, member_profile=outside_profile,
            subject="درخواست کانون دیگر", body_html="<p>متن</p>",
        )
        visible_ids = set(_visible_requests(self.president).values_list("pk", flat=True))
        self.assertIn(other_request.pk, visible_ids)
        self.assertNotIn(own_request.pk, visible_ids)
        self.assertNotIn(outside_request.pk, visible_ids)
        self.assertTrue(can_access_online_requests(self.president))
        self.assertTrue(can_view_online_request(self.president, other_request))
        self.assertFalse(can_view_online_request(self.president, own_request))
        self.assertFalse(can_view_online_request(self.president, outside_request))
        self.assertFalse(can_process_online_request(self.president, other_request))
        self.client.force_login(self.president)
        detail_request_response = self.client.get(
            reverse("secretariat:online_request_detail", args=(other_request.pk,))
        )
        self.assertEqual(detail_request_response.status_code, 200)
        start_review_response = self.client.post(
            reverse("secretariat:online_request_start_review", args=(other_request.pk,))
        )
        self.assertEqual(start_review_response.status_code, 403)
        other_request.refresh_from_db()
        self.assertEqual(other_request.status, OnlineRequest.Status.SUBMITTED)
        attachment = OnlineRequestAttachment.objects.create(
            online_request=other_request, file="private/test-president.pdf",
            original_name="test-president.pdf", content_type="application/pdf", size=10,
        )
        downloaded = record_online_request_attachment_download(
            online_request=other_request, attachment=attachment, actor=self.president,
        )
        self.assertEqual(downloaded.pk, attachment.pk)

        # Once a lawyer request is registered as a letter and enters a
        # presidential workflow stage, the same member account receives the
        # management task without becoming a StaffMembership.
        self._create_president_workflow(delegation_unit=None)
        _letter, run, _delivery, _ = self._start_letter()
        self.assertIn(run.current_delivery_id, workflow_delivery_ids_for_user(self.president))
        self.assertFalse(StaffMembership.objects.filter(user=self.president).exists())
        # The shared delivery detail page must honor the exact workflow role
        # before applying the ordinary staff-portal gate.
        self.assertEqual(
            _get_visible_delivery(self.president, run.current_delivery_id).pk,
            run.current_delivery_id,
        )
        self.client.force_login(self.president)
        detail_response = self.client.get(
            reverse("secretariat:delivery_detail", args=(run.current_delivery_id,))
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "اقدام در گردش کار / صدور دستور")
        action_response = self.client.get(
            reverse("secretariat:workflow_delivery_action", args=(run.current_delivery_id,))
        )
        self.assertEqual(action_response.status_code, 200)

    def test_president_can_choose_unit_and_delegate_to_active_employee_at_runtime(self):
        # HMB_PRESIDENT_WORKFLOW_STALE_INSTANCE_FIX_V1
        # An empty configured delegation scope lets the President choose any
        # active unit of the same association at the moment of issuing the order.
        self._create_president_workflow(delegation_unit=None)
        _letter, run, delivery, _ = self._start_letter()

        form = WorkflowRuntimeActionForm(
            data={
                "action": WorkflowStage.Action.DELEGATE,
                "description": "جهت بررسی و اعلام نظر ارجاع شود.",
                "delegation_unit": str(self.destination_unit.pk),
                "delegated_to": str(self.staff_membership.pk),
            },
            run=run, actor=self.president, delivery=delivery,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn(
            WorkflowStage.Action.DELEGATE,
            [value for value, _label in form.fields["action"].choices],
        )
        self.assertIn(self.staff_membership, form.fields["delegated_to"].queryset)
        self.assertNotIn(self.wrong_membership, form.fields["delegated_to"].queryset)
        unit_first = WorkflowRuntimeActionForm(
            data={
                "action": WorkflowStage.Action.DELEGATE,
                "description": "جهت بررسی و اعلام نظر ارجاع شود.",
                "delegation_unit": str(self.destination_unit.pk),
            },
            run=run, actor=self.president, delivery=delivery,
        )
        self.assertFalse(unit_first.is_valid())
        self.assertIn(self.staff_membership, unit_first.fields["delegated_to"].queryset)
        self.assertIn(self.staff_membership, form.fields["delegated_to"].queryset)
        self.assertNotIn(self.wrong_membership, form.fields["delegated_to"].queryset)
        self.assertNotIn(self.president.pk, form.fields["delegated_to"].queryset.values_list("user_id", flat=True))

        run, delegated_delivery = perform_workflow_action(
            delivery_id=delivery.pk,
            actor=self.president,
            action=WorkflowStage.Action.DELEGATE,
            description="جهت بررسی شرایط انتقال و اعلام نظر کارشناسی اقدام شود.",
            delegated_membership_id=self.staff_membership.pk,
            delegated_unit_id=self.destination_unit.pk,
        )
        self.assertEqual(run.current_stage.assignee_role, WorkflowStage.AssigneeRole.PRESIDENT)
        self.assertEqual(run.current_delivery_id, delegated_delivery.pk)
        self.assertEqual(delegated_delivery.recipient_user_id, self.staff.pk)
        self.assertEqual(delegated_delivery.parent_delivery_id, delivery.pk)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.FORWARDED)
        action_log = WorkflowActionLog.objects.get(
            workflow_run=run, action=WorkflowStage.Action.DELEGATE,
        )
        self.assertEqual(action_log.actor_id, self.president.pk)
        self.assertEqual(action_log.delegated_to_id, self.staff_membership.pk)
        self.assertEqual(action_log.created_delivery_id, delegated_delivery.pk)
        self.assertEqual(action_log.metadata["delegation_unit_id"], self.destination_unit.pk)
        self.assertTrue(DeliveryEvent.objects.filter(
            delivery=delegated_delivery,
            event_type=DeliveryEvent.Type.CREATED,
            actor=self.president,
        ).exists())

        # The employee receives only the delegated task and cannot make the
        # President's final decision.
        self.assertIn(delegated_delivery.pk, workflow_delivery_ids_for_user(self.staff))
        self.client.force_login(self.staff)
        delegated_detail_response = self.client.get(
            reverse("secretariat:delivery_detail", args=(delegated_delivery.pk,))
        )
        self.assertEqual(delegated_detail_response.status_code, 200)
        self.assertContains(delegated_detail_response, "اقدام در گردش کار / صدور دستور")
        delegated_action_response = self.client.get(
            reverse("secretariat:workflow_delivery_action", args=(delegated_delivery.pk,))
        )
        self.assertEqual(delegated_action_response.status_code, 200)
        delegated_form = WorkflowRuntimeActionForm(
            run=run, actor=self.staff, delivery=delegated_delivery,
        )
        delegated_actions = {value for value, _label in delegated_form.fields["action"].choices}
        self.assertEqual(
            delegated_actions,
            {WorkflowStage.Action.COMPLETE_DELEGATION},
        )
        with self.assertRaises(PermissionDenied):
            perform_workflow_action(
                delivery_id=delegated_delivery.pk, actor=self.staff,
                action=WorkflowStage.Action.APPROVE,
            )

        run, returned_delivery = perform_workflow_action(
            delivery_id=delegated_delivery.pk,
            actor=self.staff,
            action=WorkflowStage.Action.COMPLETE_DELEGATION,
            description="بررسی شرایط انتقال انجام شد؛ مدارک با ضوابط منطبق است.",
        )
        self.assertEqual(returned_delivery.pk, delivery.pk)
        self.assertEqual(run.current_delivery_id, delivery.pk)
        delivery.refresh_from_db()
        delegated_delivery.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.PENDING)
        self.assertEqual(delegated_delivery.status, Delivery.Status.COMPLETED)
        self.assertIn(delivery.pk, workflow_delivery_ids_for_user(self.president))
        self.assertNotIn(delegated_delivery.pk, workflow_delivery_ids_for_user(self.staff))

        run, _completed = perform_workflow_action(
            delivery_id=delivery.pk,
            actor=self.president,
            action=WorkflowStage.Action.APPROVE,
            description="پس از بررسی گزارش کارشناس، مورد تأیید است.",
        )
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

    def test_delegation_rejects_employee_outside_configured_unit(self):
        self._create_president_workflow(delegation_unit=self.destination_unit)
        _letter, _run, delivery, _ = self._start_letter()
        with self.assertRaises(ValidationError):
            perform_workflow_action(
                delivery_id=delivery.pk,
                actor=self.president,
                action=WorkflowStage.Action.DELEGATE,
                description="برای بررسی ارجاع شود.",
                delegated_membership_id=self.wrong_membership.pk,
                delegated_unit_id=self.destination_unit.pk,
            )
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.PENDING)
        self.assertFalse(WorkflowActionLog.objects.exists())

    def test_delegation_unit_restriction_is_only_allowed_on_association_leadership_stage(self):
        definition = WorkflowDefinition.objects.create(
            association=self.association,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش محدودیت واحد واگذاری",
            selection_key="president-no-delegation-unit-test",
            is_default=False,
            created_by=self.admin,
        )
        version = WorkflowVersion.objects.create(
            definition=definition, version_number=1,
            status=WorkflowVersion.Status.DRAFT, created_by=self.admin,
            change_note="تست اعتبارسنجی",
        )
        president_stage = WorkflowStage(
            version=version, position=1, name="ریاست",
            assignee_role=WorkflowStage.AssigneeRole.PRESIDENT,
            allowed_actions=[WorkflowStage.Action.DELEGATE],
        )
        president_stage.full_clean()  # runtime unit selection is allowed
        invalid_stage = WorkflowStage(
            version=version, position=2, name="کارمند واحد",
            assignee_role=WorkflowStage.AssigneeRole.UNIT,
            target_unit=self.destination_unit,
            delegation_unit=self.destination_unit,
            allowed_actions=[WorkflowStage.Action.DELEGATE],
        )
        with self.assertRaises(ValidationError):
            invalid_stage.full_clean()
        self.assertIn("delegation_unit", WorkflowStageFormSet.form.base_fields)


    def test_non_leadership_stage_cannot_delegate_to_arbitrary_unit(self):
        definition = WorkflowDefinition.objects.create(
            association=self.association,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار کارمند واحد",
            selection_key="staff-no-arbitrary-delegation-test",
            is_default=False,
            created_by=self.admin,
        )
        version = WorkflowVersion.objects.create(
            definition=definition, version_number=1,
            status=WorkflowVersion.Status.DRAFT, created_by=self.admin,
            change_note="تست منع واگذاری خارج از نقش",
        )
        WorkflowStage.objects.create(
            version=version, position=1, name="بررسی واحد",
            assignee_role=WorkflowStage.AssigneeRole.UNIT,
            target_unit=self.destination_unit,
            allowed_actions=[WorkflowStage.Action.DELEGATE],
        )
        publish_workflow_version(definition_id=definition.pk, version_id=version.pk, actor=self.admin)
        letter = Letter.objects.create(
            association=self.association, direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED, registration_number="PRES-STAFF-001",
            subject="نامه آزمایشی", sender_name="عضو", created_by=self.admin,
            registered_by=self.admin,
        )
        initial = Delivery.objects.create(
            letter=letter, recipient_unit=self.intake_unit, assigned_by=self.admin,
        )
        run = start_letter_workflow_if_configured(
            letter=letter, actor=self.admin,
            workflow_key="staff-no-arbitrary-delegation-test", delivery=initial,
        )
        with self.assertRaises(ValidationError):
            perform_workflow_action(
                delivery_id=run.current_delivery_id, actor=self.staff,
                action=WorkflowStage.Action.DELEGATE,
                description="واگذاری غیرمجاز",
                delegated_membership_id=self.wrong_membership.pk,
                delegated_unit_id=self.other_unit.pk,
            )

    def test_president_cannot_decide_their_own_online_request(self):
        self._create_president_workflow(delegation_unit=self.destination_unit)
        letter, _run, delivery, _request = self._start_letter(requester_profile=self.president_profile)
        with self.assertRaises(PermissionDenied):
            perform_workflow_action(
                delivery_id=delivery.pk, actor=self.president,
                action=WorkflowStage.Action.APPROVE,
            )
        self.assertTrue(
            OnlineRequest.objects.filter(registered_letter=letter, member_profile__user=self.president).exists()
        )
        self.assertFalse(WorkflowActionLog.objects.filter(delivery=delivery).exists())

        # Recusal remains actionable: the President can send the personal request
        # to a different employee with a written instruction.
        _run, delegated = perform_workflow_action(
            delivery_id=delivery.pk, actor=self.president,
            action=WorkflowStage.Action.DELEGATE,
            description="به‌علت تعارض منافع، جهت رسیدگی مستقل ارجاع شود.",
            delegated_membership_id=self.staff_membership.pk,
            delegated_unit_id=self.destination_unit.pk,
        )
        self.assertEqual(delegated.recipient_user_id, self.staff.pk)
