from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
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
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from .models import Delivery, DeliveryEvent, Letter
from .workflow_models import WorkflowActionLog, WorkflowDefinition, WorkflowRun, WorkflowStage, WorkflowVersion
from .workflow_runtime_views import WorkflowRuntimeActionForm
from .workflow_services import (
    SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
    can_start_secretariat_president_review,
    start_letter_workflow_if_configured,
    workflow_delivery_ids_for_user,
)
from .services import register_letter

User = get_user_model()


class SelectiveSecretariatPresidentReviewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="selective-pres-admin",
            email="selective-pres-admin@example.test",
            password="Strong-Test-Password-123!",
        )
        self.association = Association.objects.create(
            name="کانون آزمون ارجاع انتخابی ریاست",
            code="selective-pres-test",
            is_active=True,
        )
        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
            unit_type=OrganizationalUnit.UnitType.SECRETARIAT,
            is_active=True,
            is_routable=True,
        )
        self.review_unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="واحد بررسی امور اعضا",
            code="member-review",
            unit_type=OrganizationalUnit.UnitType.DEPARTMENT,
            is_active=True,
            is_routable=True,
        )
        self.employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)

        self.registrar, self.registrar_membership = self._staff(
            "selective-pres-registrar", "SEL-REG-001", self.secretariat,
        )
        self.router, self.router_membership = self._staff(
            "selective-pres-router", "SEL-REG-002", self.secretariat,
        )
        self.reviewer, self.reviewer_membership = self._staff(
            "selective-pres-reviewer", "SEL-REV-001", self.review_unit,
        )

        self.president = User.objects.create_user(
            username="selective-pres-president",
            password="Strong-Test-Password-123!",
        )
        self.president_profile = MemberProfile.objects.create(
            user=self.president,
            first_name="رئیس",
            last_name="آزمایشی",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        self.president_membership = MemberAssociationMembership.objects.create(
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
        self.president_appointment = OrganizationalAppointment.objects.create(
            association=self.association,
            position=self.president_position,
            member_association_membership=self.president_membership,
            started_at=timezone.localdate(),
        )

    def _staff(self, username, employee_number, unit):
        user = User.objects.create_user(
            username=username,
            password="Strong-Test-Password-123!",
        )
        user.groups.add(self.employee_group)
        membership = StaffMembership.objects.create(
            user=user,
            association=self.association,
            employee_number=employee_number,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=unit,
            role=UnitAssignment.Role.STAFF,
            is_active=True,
            is_primary=True,
        )
        return user, membership

    def _draft(self, subject):
        return Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.DRAFT,
            subject=subject,
            body="متن نامه آزمایشی",
            sender_name="وکیل متقاضی",
            created_by=self.registrar,
        )

    def _configure(self):
        call_command(
            "configure_secretariat_president_review_workflow",
            apply=True,
            association_id=self.association.pk,
            verbosity=0,
        )
        definition = WorkflowDefinition.objects.get(
            association=self.association,
            direction=WorkflowDefinition.Direction.INCOMING,
            selection_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
        )
        version = definition.versions.get(status=WorkflowVersion.Status.ACTIVE)
        return definition, version

    def test_selective_handoff_full_cycle_and_default_registration_is_unchanged(self):
        definition, version = self._configure()
        self.assertFalse(definition.is_default)
        self.assertFalse(
            WorkflowDefinition.objects.filter(
                association=self.association,
                direction=WorkflowDefinition.Direction.INCOMING,
                is_default=True,
            ).exists()
        )
        stages = list(version.stages.order_by("position"))
        self.assertEqual(len(stages), 2)
        self.assertEqual(stages[0].assignee_role, WorkflowStage.AssigneeRole.UNIT)
        self.assertEqual(stages[0].target_unit_id, self.secretariat.pk)
        self.assertEqual(stages[1].assignee_role, WorkflowStage.AssigneeRole.PRESIDENT)

        # Ordinary registration must not be captured by this keyed, non-default workflow.
        letter = self._draft("درخواست انتقالی وکیل")
        letter, intake = register_letter(
            letter_id=letter.pk,
            actor=self.registrar,
            registration_number="SEL-1405-0001",
            intake_unit_id=self.secretariat.pk,
        )
        self.assertEqual(intake.recipient_unit_id, self.secretariat.pk)
        self.assertEqual(intake.status, Delivery.Status.RECEIVED)
        self.assertFalse(WorkflowRun.objects.filter(letter=letter).exists())

        # The creator/registrar cannot approve their own initial handoff; another
        # currently assigned Secretariat employee sees the selective action.
        self.assertFalse(can_start_secretariat_president_review(delivery=intake, actor=self.registrar))
        self.assertTrue(can_start_secretariat_president_review(delivery=intake, actor=self.router))
        self.client.force_login(self.router)
        detail = self.client.get(reverse("secretariat:delivery_detail", args=(intake.pk,)))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "ارجاع به رئیس کانون")

        sent = self.client.post(
            reverse("secretariat:workflow_send_to_president", args=(intake.pk,)),
        )
        self.assertEqual(sent.status_code, 302)
        run = WorkflowRun.objects.get(letter=letter)
        run.refresh_from_db()
        self.assertEqual(run.current_stage.assignee_role, WorkflowStage.AssigneeRole.PRESIDENT)
        president_delivery = run.current_delivery
        self.assertEqual(president_delivery.recipient_user_id, self.president.pk)
        intake.refresh_from_db()
        self.assertEqual(intake.status, Delivery.Status.FORWARDED)
        self.assertIn(president_delivery.pk, workflow_delivery_ids_for_user(self.president))
        self.assertFalse(StaffMembership.objects.filter(user=self.president).exists())

        # President issues a documented instruction to an employee in a chosen unit.
        self.client.force_login(self.president)
        president_action_url = reverse("secretariat:workflow_delivery_action", args=(president_delivery.pk,))
        president_action = self.client.post(president_action_url, {
            "action": WorkflowStage.Action.DELEGATE,
            "description": "شرایط انتقال بررسی و نتیجه مستند اعلام شود.",
            "delegation_unit": str(self.review_unit.pk),
            "delegated_to": str(self.reviewer_membership.pk),
        })
        self.assertEqual(president_action.status_code, 302)
        run.refresh_from_db()
        delegated_delivery = run.current_delivery
        self.assertEqual(delegated_delivery.recipient_user_id, self.reviewer.pk)
        self.assertEqual(run.current_stage.assignee_role, WorkflowStage.AssigneeRole.PRESIDENT)
        self.assertTrue(WorkflowActionLog.objects.filter(
            workflow_run=run,
            action=WorkflowStage.Action.DELEGATE,
            actor=self.president,
            delegated_to=self.reviewer_membership,
        ).exists())

        # Employee reports findings on the exact delegated delivery; no final decision privilege.
        self.client.force_login(self.reviewer)
        delegated_action_url = reverse("secretariat:workflow_delivery_action", args=(delegated_delivery.pk,))
        report_response = self.client.post(delegated_action_url, {
            "action": WorkflowStage.Action.COMPLETE_DELEGATION,
            "description": "بررسی انجام شد؛ مدارک با شرایط انتقال مطابقت دارد.",
        })
        self.assertEqual(report_response.status_code, 302)
        run.refresh_from_db()
        self.assertEqual(run.current_delivery_id, president_delivery.pk)
        self.assertEqual(run.current_stage.assignee_role, WorkflowStage.AssigneeRole.PRESIDENT)
        self.assertNotIn(delegated_delivery.pk, workflow_delivery_ids_for_user(self.reviewer))

        # President receives the report and makes the final decision.
        self.client.force_login(self.president)
        final_response = self.client.post(
            reverse("secretariat:workflow_delivery_action", args=(president_delivery.pk,)),
            {
                "action": WorkflowStage.Action.APPROVE,
                "description": "گزارش بررسی ملاحظه شد؛ درخواست تأیید می‌شود.",
            },
        )
        self.assertEqual(final_response.status_code, 302)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

        # A later ordinary incoming letter still lands only in the Secretariat inbox.
        ordinary = self._draft("نامه عادی بدون ارجاع ریاست")
        ordinary, ordinary_intake = register_letter(
            letter_id=ordinary.pk,
            actor=self.registrar,
            registration_number="SEL-1405-0002",
            intake_unit_id=self.secretariat.pk,
        )
        self.assertFalse(WorkflowRun.objects.filter(letter=ordinary).exists())
        self.assertEqual(ordinary_intake.recipient_unit_id, self.secretariat.pk)
        self.assertEqual(ordinary_intake.status, Delivery.Status.RECEIVED)

    def test_configuration_preview_does_not_create_records_and_apply_is_idempotent(self):
        call_command(
            "configure_secretariat_president_review_workflow",
            association_id=self.association.pk,
            verbosity=0,
        )
        self.assertFalse(WorkflowDefinition.objects.filter(
            association=self.association,
            selection_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
        ).exists())
        first, _version = self._configure()
        second, _version2 = self._configure()
        self.assertEqual(first.pk, second.pk)
        self.assertFalse(second.is_default)
