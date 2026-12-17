from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .models import Delivery, DeliveryEvent, Letter
from .workflow_models import WorkflowActionLog, WorkflowDefinition, WorkflowRun, WorkflowStage, WorkflowVersion
from .workflow_services import (
    can_user_act_on_workflow_delivery, is_workflow_controlled_delivery,
    perform_workflow_action, publish_workflow_version, start_letter_workflow_if_configured,workflow_delivery_ids_for_user,
)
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
