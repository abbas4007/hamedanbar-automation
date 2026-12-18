from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from apps.organizations.appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from apps.members.models import MemberProfile
from .models import Delivery, DeliveryEvent, Letter
from .workflow_models import WorkflowActionLog, WorkflowDefinition, WorkflowRun, WorkflowStage, WorkflowVersion
from .workflow_services import (
    actor_can_handle_workflow_stage, can_user_act_on_workflow_delivery,
    has_workflow_leadership_role, is_workflow_controlled_delivery,
    perform_workflow_action, publish_workflow_version,
    start_letter_workflow_if_configured, workflow_delivery_ids_for_user,
)
from .services import (
    assign_delivery_to_employee, complete_delivery, mark_delivery_received,
    return_delivery, route_delivery_to_unit,
)
from .member_delivery_services import send_registered_letter_to_member
from unittest.mock import patch
from django.urls import reverse


User = get_user_model()


class WorkflowRuntimeTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="runtime-admin", email="runtime-admin@example.test", password="Strong-Test-Password-123!"
        )
        self.staff_user = User.objects.create_user(username="runtime-manager", password="Strong-Test-Password-123!")
        self.other_user = User.objects.create_user(username="runtime-outsider", password="Strong-Test-Password-123!")
        self.unit_staff_user = User.objects.create_user(
            username="runtime-unit-staff", password="Strong-Test-Password-123!"
        )
        self.association = Association.objects.create(name="کانون آزمون گردش کار", code="runtime-wf", is_active=True)
        self.unit = OrganizationalUnit.objects.create(association=self.association, name="واحد بررسی", code="review", is_active=True)
        self.intake_unit = OrganizationalUnit.objects.create(association=self.association, name="دبیرخانه", code="secretariat", is_active=True)
        self.membership = StaffMembership.objects.create(
            user=self.staff_user, association=self.association, employee_number="RT-001",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=self.membership, unit=self.unit,
            role=UnitAssignment.Role.UNIT_MANAGER,
        )
        self.unit_staff_membership = StaffMembership.objects.create(
            user=self.unit_staff_user,
            association=self.association,
            employee_number="RT-002",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=self.unit_staff_membership,
            unit=self.unit,
            role=UnitAssignment.Role.STAFF,
        )
        definition = WorkflowDefinition.objects.create(
            association=self.association, direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار آزمون", selection_key="runtime-test", is_default=True,
            created_by=self.admin,
        )
        version = WorkflowVersion.objects.create(
            definition=definition, version_number=1, status=WorkflowVersion.Status.DRAFT,
            created_by=self.admin, change_note="test",
        )
        self.stage_one = WorkflowStage.objects.create(
            version=version, position=1, name="بررسی دبیرخانه",
            assignee_role=WorkflowStage.AssigneeRole.UNIT_MANAGER, target_unit=self.unit,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.REJECT,
                             WorkflowStage.Action.COMMENT, WorkflowStage.Action.HOLD,
                             WorkflowStage.Action.RETURN, WorkflowStage.Action.REFER],
        )
        self.stage_two = WorkflowStage.objects.create(
            version=version, position=2, name="تأیید نهایی دبیرخانه",
            assignee_role=WorkflowStage.AssigneeRole.UNIT_MANAGER, target_unit=self.unit,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.REJECT,
                             WorkflowStage.Action.COMMENT],
        )
        self.version = publish_workflow_version(definition_id=definition.pk, version_id=version.pk, actor=self.admin)
        self.letter = Letter.objects.create(
            association=self.association, direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED, registration_number="RT-1405-0001",
            subject="نامه آزمون گردش کار", sender_name="فرستنده آزمون",
            created_by=self.admin, registered_by=self.admin,
        )
        self.initial_delivery = Delivery.objects.create(
            letter=self.letter, recipient_unit=self.intake_unit, assigned_by=self.admin,
        )
        self.run = start_letter_workflow_if_configured(
            letter=self.letter, actor=self.admin, workflow_key="runtime-test", delivery=self.initial_delivery,
        )
        self.delivery = self.run.current_delivery

    def test_workflow_action_http_endpoint_denies_confidential_content_access(self) :
        self.letter.confidentiality = Letter.Confidentiality.CONFIDENTIAL
        self.letter.save(update_fields = ["confidentiality"])

        # اطمینان از اینکه کاربر واقعاً مسئول مرحله جاری است.
        self.assertTrue(
            can_user_act_on_workflow_delivery(
                delivery = self.delivery,
                actor = self.staff_user,
            )
        )

        url = reverse(
            "secretariat:workflow_delivery_action",
            kwargs = {"delivery_id" : self.delivery.pk},
        )

        self.client.force_login(self.staff_user)

        original_status = self.delivery.status

        with patch(
                "apps.secretariat.workflow_runtime_views.can_view_confidential_delivery_content",
                return_value = False,
        ) :
            # دسترسی مستقیم با GET
            get_response = self.client.get(url)
            self.assertEqual(get_response.status_code, 403)

            # تلاش برای اقدام مستقیم با POST
            post_response = self.client.post(
                url,
                {
                    "action" : WorkflowStage.Action.APPROVE,
                    "description" : "تست جلوگیری از دسترسی غیرمجاز",
                },
            )
            self.assertEqual(post_response.status_code, 403)

        self.run.refresh_from_db()
        self.delivery.refresh_from_db()

        # هیچ تغییری در گردش کار ایجاد نشده باشد.
        self.assertEqual(self.run.status, WorkflowRun.Status.RUNNING)
        self.assertEqual(self.run.current_delivery_id, self.delivery.pk)
        self.assertEqual(self.delivery.status, original_status)

        self.assertFalse(
            WorkflowActionLog.objects.filter(
                workflow_run = self.run,
            ).exists()
        )
    def test_confidential_workflow_action_is_denied_when_content_policy_denies_actor(self) :
        self.letter.confidentiality = Letter.Confidentiality.CONFIDENTIAL
        self.letter.save(update_fields = ["confidentiality"])

        # کاربر از نظر گردش کار، مسئول مرحله جاری است.
        self.assertTrue(
            can_user_act_on_workflow_delivery(
                delivery = self.delivery,
                actor = self.staff_user,
            )
        )

        # اما سیاست دسترسی به محتوای محرمانه اجازه نمی‌دهد.
        with patch(
                "apps.secretariat.confidentiality.can_view_confidential_delivery_content",
                return_value = False,
        ) :
            with self.assertRaises(PermissionDenied) :
                perform_workflow_action(
                    delivery_id = self.delivery.pk,
                    actor = self.staff_user,
                    action = WorkflowStage.Action.APPROVE,
                )

        self.run.refresh_from_db()
        self.delivery.refresh_from_db()

        self.assertEqual(self.run.status, WorkflowRun.Status.RUNNING)
        self.assertEqual(self.run.current_delivery_id, self.delivery.pk)
        self.assertEqual(self.delivery.status, Delivery.Status.PENDING)
        self.assertFalse(
            WorkflowActionLog.objects.filter(workflow_run = self.run).exists()
        )

    def test_confidential_delivery_is_not_in_workflow_inbox_when_content_policy_denies_access(self) :
        self.letter.confidentiality = Letter.Confidentiality.CONFIDENTIAL
        self.letter.save(update_fields = ["confidentiality"])

        with patch(
                "apps.secretariat.confidentiality.can_view_confidential_delivery_content",
                return_value = False,
        ) :
            delivery_ids = workflow_delivery_ids_for_user(self.staff_user)

        self.assertNotIn(self.delivery.pk, delivery_ids)

    def test_start_routes_registration_delivery_to_configured_first_stage(self):
        self.initial_delivery.refresh_from_db()
        self.assertEqual(self.initial_delivery.status, Delivery.Status.FORWARDED)
        self.assertEqual(self.delivery.recipient_unit_id, self.unit.pk)
        self.assertEqual(self.delivery.parent_delivery_id, self.initial_delivery.pk)
        self.assertTrue(DeliveryEvent.objects.filter(
            delivery=self.initial_delivery, event_type=DeliveryEvent.Type.FORWARDED,
        ).exists())

    def test_unauthorized_staff_cannot_act_on_stage(self):
        with self.assertRaises(PermissionDenied):
            perform_workflow_action(
                delivery_id=self.delivery.pk, actor=self.other_user,
                action=WorkflowStage.Action.APPROVE,
            )

    def test_approve_moves_delivery_to_next_stage_and_preserves_history(self):
        run, next_delivery = perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user,
            action=WorkflowStage.Action.APPROVE, description="بررسی شد",
        )
        self.delivery.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(self.delivery.status, Delivery.Status.FORWARDED)
        self.assertEqual(run.current_stage_id, self.stage_two.pk)
        self.assertEqual(run.current_delivery_id, next_delivery.pk)
        self.assertEqual(next_delivery.parent_delivery_id, self.delivery.pk)
        self.assertTrue(WorkflowActionLog.objects.filter(workflow_run=run, action=WorkflowStage.Action.APPROVE).exists())
        self.assertTrue(DeliveryEvent.objects.filter(delivery=self.delivery, event_type=DeliveryEvent.Type.FORWARDED).exists())

    def test_final_approval_completes_run(self):
        _, second = perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.APPROVE,
        )
        run, final_delivery = perform_workflow_action(
            delivery_id=second.pk, actor=self.staff_user, action=WorkflowStage.Action.APPROVE,
        )
        run.refresh_from_db()
        final_delivery.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertIsNotNone(run.completed_at)
        self.assertEqual(final_delivery.status, Delivery.Status.COMPLETED)

    def test_reject_closes_run_and_delivery(self):
        run, _ = perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user,
            action=WorkflowStage.Action.REJECT, description="مدرک کافی نیست",
        )
        run.refresh_from_db()
        self.delivery.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.REJECTED)
        self.assertEqual(self.delivery.status, Delivery.Status.RETURNED)
        self.assertIsNotNone(run.completed_at)

    def test_comment_does_not_move_current_stage(self):
        run, same_delivery = perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user,
            action=WorkflowStage.Action.COMMENT, description="یادداشت داخلی",
        )
        self.assertEqual(run.current_stage_id, self.stage_one.pk)
        self.assertEqual(same_delivery.pk, self.delivery.pk)
        self.assertTrue(DeliveryEvent.objects.filter(delivery=self.delivery, event_type=DeliveryEvent.Type.NOTE_ADDED).exists())

    def test_hold_requires_resume_before_transition(self):
        run, _ = perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.HOLD,
            description="در انتظار پاسخ مرجع بیرونی",
        )
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.ON_HOLD)
        with self.assertRaises(ValidationError):
            perform_workflow_action(
                delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.APPROVE,
            )
        perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.RESUME,
        )
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.RUNNING)

    def test_stale_delivery_cannot_be_approved_twice(self):
        perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.APPROVE,
        )
        with self.assertRaises(ValidationError):
            perform_workflow_action(
                delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.APPROVE,
            )

    def test_stale_parent_delivery_is_denied_while_workflow_is_active(self):
        _run, next_delivery = perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user,
            action=WorkflowStage.Action.APPROVE,
        )
        self.assertTrue(is_workflow_controlled_delivery(self.initial_delivery))
        self.assertFalse(can_user_act_on_workflow_delivery(delivery=self.initial_delivery, actor=self.staff_user))
        self.assertTrue(is_workflow_controlled_delivery(next_delivery))

    def test_action_log_is_immutable(self):
        perform_workflow_action(
            delivery_id=self.delivery.pk, actor=self.staff_user, action=WorkflowStage.Action.COMMENT,
            description="نظر آزمایشی برای بررسی تغییرناپذیری تاریخچه",
        )
        log = WorkflowActionLog.objects.get(workflow_run=self.run)
        with self.assertRaises(ValidationError):
            log.delete()

    def test_same_unit_staff_cannot_use_legacy_status_actions_for_manager_stage(self):
        """Unit membership alone must not bypass the workflow's UNIT_MANAGER stage."""
        self.assertFalse(
            can_user_act_on_workflow_delivery(
                delivery=self.delivery,
                actor=self.unit_staff_user,
            )
        )
        original_status = self.delivery.status

        for operation in (
            lambda: mark_delivery_received(
                delivery_id=self.delivery.pk, actor=self.unit_staff_user
            ),
            lambda: complete_delivery(
                delivery_id=self.delivery.pk, actor=self.unit_staff_user
            ),
            lambda: return_delivery(
                delivery_id=self.delivery.pk,
                actor=self.unit_staff_user,
                reason="تست تلاش غیرمجاز",
            ),
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(ValidationError):
                    operation()

        self.delivery.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(self.delivery.status, original_status)
        self.assertEqual(self.run.current_delivery_id, self.delivery.pk)
        self.assertFalse(WorkflowActionLog.objects.filter(workflow_run=self.run).exists())

    def test_active_workflow_blocks_legacy_manual_routing_and_assignment(self):
        target_unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="واحد مقصد جایگزین",
            code="runtime-target",
            is_active=True,
        )
        for operation in (
            lambda: route_delivery_to_unit(
                delivery_id=self.delivery.pk,
                recipient_unit_id=target_unit.pk,
                actor=self.staff_user,
            ),
            lambda: assign_delivery_to_employee(
                delivery_id=self.delivery.pk,
                recipient_user_id=self.other_user.pk,
                actor=self.staff_user,
            ),
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(ValidationError):
                    operation()

        self.delivery.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(self.run.current_delivery_id, self.delivery.pk)
        self.assertEqual(self.delivery.status, Delivery.Status.PENDING)

    def test_active_workflow_blocks_legacy_direct_member_dispatch(self):
        with self.assertRaises(ValidationError):
            send_registered_letter_to_member(
                parent_delivery_id=self.delivery.pk,
                member_profile_id=999999,
                actor=self.staff_user,
            )

        self.delivery.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(self.run.current_delivery_id, self.delivery.pk)
        self.assertEqual(self.delivery.status, Delivery.Status.PENDING)

    def test_current_stage_manager_can_still_receive_delivery(self):
        received = mark_delivery_received(
            delivery_id=self.delivery.pk,
            actor=self.staff_user,
        )
        self.assertEqual(received.status, Delivery.Status.RECEIVED)

    def test_current_stage_assignee_must_use_workflow_for_complete_or_return(self):
        received = mark_delivery_received(
            delivery_id=self.delivery.pk,
            actor=self.staff_user,
        )
        self.assertEqual(received.status, Delivery.Status.RECEIVED)

        for operation in (
            lambda: complete_delivery(
                delivery_id=self.delivery.pk,
                actor=self.staff_user,
                description="تلاش برای بستن خارج از موتور گردش",
            ),
            lambda: return_delivery(
                delivery_id=self.delivery.pk,
                actor=self.staff_user,
                reason="تلاش برای عودت خارج از موتور گردش",
            ),
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(ValidationError):
                    operation()

        self.delivery.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(self.delivery.status, Delivery.Status.RECEIVED)
        self.assertEqual(self.run.status, WorkflowRun.Status.RUNNING)
        self.assertEqual(self.run.current_delivery_id, self.delivery.pk)
        self.assertFalse(WorkflowActionLog.objects.filter(workflow_run=self.run).exists())

    def test_active_run_fails_closed_when_current_delivery_is_terminal(self):
        Delivery.objects.filter(pk=self.delivery.pk).update(
            status=Delivery.Status.COMPLETED,
        )

        self.assertFalse(
            can_user_act_on_workflow_delivery(
                delivery=self.delivery,
                actor=self.staff_user,
            )
        )
        self.assertNotIn(
            self.delivery.pk,
            workflow_delivery_ids_for_user(self.staff_user),
        )
        with self.assertRaises(ValidationError):
            perform_workflow_action(
                delivery_id=self.delivery.pk,
                actor=self.staff_user,
                action=WorkflowStage.Action.APPROVE,
            )
        self.assertFalse(WorkflowActionLog.objects.filter(workflow_run=self.run).exists())


    def test_active_member_president_can_receive_and_process_presidential_workflow(self):
        from django.utils import timezone
        from apps.members.models import MemberProfile
        from apps.organizations.appointment_models import (
            MemberAssociationMembership,
            OrganizationalAppointment,
            OrganizationalPosition,
        )
        from apps.secretariat.workflow_runtime_views import _require_workflow_staff
        from apps.secretariat.confidentiality import can_view_confidential_delivery_content

        president_user = User.objects.create_user(
            username="runtime-member-president",
            password="Strong-Test-Password-123!",
        )
        profile = MemberProfile.objects.create(
            user=president_user,
            first_name="رئیس",
            last_name="آزمایشی",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        member_membership = MemberAssociationMembership.objects.create(
            member_profile=profile,
            association=self.association,
            started_at=timezone.localdate(),
        )
        president_position = OrganizationalPosition.objects.create(
            association=self.association,
            code="president",
            title="رئیس کانون",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=1,
            allow_members=True,
            eligible_member_types=[MemberProfile.MemberType.LAWYER],
            allow_staff=True,
        )
        appointment = OrganizationalAppointment.objects.create(
            association=self.association,
            position=president_position,
            member_association_membership=member_membership,
            started_at=timezone.localdate(),
        )

        definition = WorkflowDefinition.objects.create(
            association=self.association,
            direction=WorkflowDefinition.Direction.OUTGOING,
            name="گردش ریاست",
            selection_key="runtime-president-test",
            is_default=False,
            created_by=self.admin,
        )
        version = WorkflowVersion.objects.create(
            definition=definition,
            version_number=1,
            status=WorkflowVersion.Status.DRAFT,
            created_by=self.admin,
            change_note="test president appointment integration",
        )
        WorkflowStage.objects.create(
            version=version,
            position=1,
            name="تأیید رئیس کانون",
            assignee_role=WorkflowStage.AssigneeRole.PRESIDENT,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.REJECT],
        )
        WorkflowStage.objects.create(
            version=version,
            position=2,
            name="بازبینی توسط اقدام‌کننده قبلی",
            assignee_role=WorkflowStage.AssigneeRole.PREVIOUS_ACTOR,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.REJECT],
        )
        publish_workflow_version(
            definition_id=definition.pk,
            version_id=version.pk,
            actor=self.admin,
        )
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.OUTGOING,
            status=Letter.Status.REGISTERED,
            registration_number="RT-PRES-0001",
            subject="نامه برای تأیید ریاست",
            body="متن آزمایشی",
            origin_unit=self.unit,
            created_by=self.admin,
            registered_by=self.admin,
            confidentiality=Letter.Confidentiality.CONFIDENTIAL,
        )
        initial = Delivery.objects.create(
            letter=letter,
            recipient_unit=self.intake_unit,
            assigned_by=self.admin,
        )
        run = start_letter_workflow_if_configured(
            letter=letter,
            actor=self.admin,
            workflow_key="runtime-president-test",
            delivery=initial,
        )
        president_delivery = run.current_delivery

        self.assertEqual(president_delivery.recipient_user_id, president_user.pk)
        self.assertIsNone(president_delivery.recipient_unit_id)
        self.assertTrue(
            can_user_act_on_workflow_delivery(
                delivery=president_delivery,
                actor=president_user,
            )
        )
        self.assertIn(
            president_delivery.pk,
            workflow_delivery_ids_for_user(president_user),
        )
        self.assertTrue(
            can_view_confidential_delivery_content(
                actor=president_user,
                delivery=president_delivery,
            )
        )
        _require_workflow_staff(president_user)

        previous_actor_run, previous_actor_delivery = perform_workflow_action(
            delivery_id=president_delivery.pk,
            actor=president_user,
            action=WorkflowStage.Action.APPROVE,
        )
        self.assertEqual(previous_actor_run.status, WorkflowRun.Status.RUNNING)
        self.assertEqual(previous_actor_delivery.recipient_user_id, president_user.pk)
        self.assertIn(
            previous_actor_delivery.pk,
            workflow_delivery_ids_for_user(president_user),
        )
        self.assertTrue(
            can_user_act_on_workflow_delivery(
                delivery=previous_actor_delivery,
                actor=president_user,
            )
        )
        _require_workflow_staff(president_user)

        # Ending the presidency must remove the leadership privilege, but the
        # explicit Previous Actor task remains available while professional
        # membership is still active.
        appointment.ended_at = timezone.localdate()
        appointment.save()
        self.assertFalse(
            has_workflow_leadership_role(
                president_user,
                association_id=self.association.pk,
                role_codes=(WorkflowStage.AssigneeRole.PRESIDENT,),
            )
        )
        self.assertIn(
            previous_actor_delivery.pk,
            workflow_delivery_ids_for_user(president_user),
        )
        _require_workflow_staff(president_user)
        self.assertTrue(
            can_user_act_on_workflow_delivery(
                delivery=previous_actor_delivery,
                actor=president_user,
            )
        )

        completed_run, completed_delivery = perform_workflow_action(
            delivery_id=previous_actor_delivery.pk,
            actor=president_user,
            action=WorkflowStage.Action.APPROVE,
        )
        self.assertEqual(completed_run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(completed_delivery.status, Delivery.Status.COMPLETED)
        with self.assertRaises(PermissionDenied):
            _require_workflow_staff(president_user)


    def test_unit_appointee_can_access_only_their_unit_workflow_stage(self):
        member_user = User.objects.create_user(
            username="runtime-commission-member",
            password="Strong-Test-Password-123!",
        )
        profile = MemberProfile.objects.create(
            user=member_user,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
            license_number="RT-APP-1001",
        )
        member_bar = MemberAssociationMembership.objects.create(
            member_profile=profile,
            association=self.association,
        )
        position = OrganizationalPosition.objects.create(
            association=self.association,
            title="عضو واحد بررسی",
            scope=OrganizationalPosition.Scope.UNIT,
            unit_type=self.unit.unit_type,
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=False,
        )
        OrganizationalAppointment.objects.create(
            association=self.association,
            unit=self.unit,
            position=position,
            member_association_membership=member_bar,
        )

        definition = WorkflowDefinition.objects.create(
            association=self.association,
            direction=WorkflowDefinition.Direction.OUTGOING,
            name="گردش کار واحدی عضو منصوب",
            selection_key="professional-unit-appointment",
            created_by=self.admin,
        )
        version = WorkflowVersion.objects.create(
            definition=definition,
            version_number=1,
            status=WorkflowVersion.Status.DRAFT,
            created_by=self.admin,
            change_note="آزمون انتساب واحدی",
        )
        stage = WorkflowStage.objects.create(
            version=version,
            position=1,
            name="رسیدگی عضو منصوب واحد",
            assignee_role=WorkflowStage.AssigneeRole.UNIT_STAFF,
            target_unit=self.unit,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.COMMENT],
        )
        version = publish_workflow_version(
            definition_id=definition.pk,
            version_id=version.pk,
            actor=self.admin,
        )

        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.OUTGOING,
            status=Letter.Status.REGISTERED,
            registration_number="RT-APP-1405-0001",
            subject="نامه گردش کار عضو منصوب",
            sender_name="کانون آزمون",
            created_by=self.admin,
            registered_by=self.admin,
        )
        intake_delivery = Delivery.objects.create(
            letter=letter,
            recipient_unit=self.intake_unit,
            assigned_by=self.admin,
        )
        run = start_letter_workflow_if_configured(
            letter=letter,
            actor=self.admin,
            workflow_key="professional-unit-appointment",
            delivery=intake_delivery,
        )
        current_delivery = run.current_delivery

        self.assertEqual(run.current_stage_id, stage.pk)
        self.assertTrue(
            actor_can_handle_workflow_stage(
                run=run,
                stage=run.current_stage,
                actor=member_user,
                delivery=current_delivery,
            )
        )
        self.assertTrue(
            can_user_act_on_workflow_delivery(
                delivery=current_delivery,
                actor=member_user,
            )
        )
        self.assertIn(
            current_delivery.pk,
            workflow_delivery_ids_for_user(member_user),
        )

        # Unit appointment grants a unit task, not the manager-only stage role.
        self.assertFalse(
            actor_can_handle_workflow_stage(
                run=self.run,
                stage=self.run.current_stage,
                actor=member_user,
                delivery=self.delivery,
            )
        )

        self.client.force_login(member_user)
        response = self.client.get(
            reverse(
                "secretariat:workflow_delivery_action",
                kwargs={"delivery_id": current_delivery.pk},
            )
        )
        self.assertEqual(response.status_code, 200)
