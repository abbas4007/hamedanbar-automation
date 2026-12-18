from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .models import Letter
from .workflow_models import WorkflowDefinition, WorkflowRun, WorkflowStage, WorkflowVersion
from .workflow_forms import WorkflowStageForm
from .workflow_services import set_workflow_default
from .workflow_services import (
    clone_workflow_version,
    create_workflow_definition,
    publish_workflow_version,
    require_workflow_manager,
    start_letter_workflow_if_configured,
)
from apps.members.models import MemberProfile

from apps.organizations.appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)

User = get_user_model()


class WorkflowConfigurationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="workflow-admin",
            email="workflow-admin@example.test",
            password="Strong-Test-Password-123!",
        )
        self.association = Association.objects.create(
            name="کانون آزمایشی",
            code="workflow-test",
            is_active=True,
        )
        self.unit_one = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
            is_active=True,
        )
        self.unit_two = OrganizationalUnit.objects.create(
            association=self.association,
            name="واحد حقوقی",
            code="legal",
            is_active=True,
        )

    def create_definition(self, direction=WorkflowDefinition.Direction.INCOMING):
        return create_workflow_definition(
            association_id=self.association.pk,
            direction=direction,
            name="گردش نامه وارده",
            actor=self.admin,
        )

    def add_unit_stage(self, version, position=1, unit=None, name="بررسی دبیرخانه"):
        return WorkflowStage.objects.create(
            version=version,
            position=position,
            name=name,
            assignee_role=WorkflowStage.AssigneeRole.UNIT_MANAGER,
            target_unit=unit or self.unit_one,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.REFER],
        )

    def test_create_definition_creates_first_draft_version(self):
        definition, version = self.create_definition()
        self.assertEqual(definition.association, self.association)
        self.assertEqual(definition.direction, WorkflowDefinition.Direction.INCOMING)
        self.assertEqual(version.version_number, 1)
        self.assertEqual(version.status, WorkflowVersion.Status.DRAFT)
        self.assertFalse(version.stages.exists())

    def test_only_superuser_or_active_association_leader_can_manage(self):
        ordinary_user = User.objects.create_user(
            username="ordinary-workflow-user",
            password="Strong-Test-Password-123!",
        )
        with self.assertRaises(PermissionDenied):
            require_workflow_manager(user=ordinary_user, association=self.association)

        leader = User.objects.create_user(
            username="workflow-president",
            password="Strong-Test-Password-123!",
        )
        profile = MemberProfile.objects.create(
            user=leader,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )

        member_membership = MemberAssociationMembership.objects.create(
            member_profile=profile,
            association=self.association,
        )

        president_position = OrganizationalPosition.objects.create(
            association=self.association,
            code="president",
            title="رئیس کانون",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            max_active_holders=1,
            allow_members=True,
            eligible_member_types=[MemberProfile.MemberType.LAWYER],
            allow_staff=False,
        )

        OrganizationalAppointment.objects.create(
            association=self.association,
            position=president_position,
            member_association_membership=member_membership,
        )

        self.assertTrue(
            require_workflow_manager(
                user=leader,
                association=self.association,
            )
        )

        self.assertTrue(require_workflow_manager(user=leader, association=self.association))

    def test_stage_requires_unit_for_unit_roles(self):
        _, version = self.create_definition()
        stage = WorkflowStage(
            version=version,
            position=1,
            name="بررسی واحد",
            assignee_role=WorkflowStage.AssigneeRole.UNIT_STAFF,
            target_unit=None,
            allowed_actions=[WorkflowStage.Action.APPROVE],
        )
        with self.assertRaises(ValidationError):
            stage.full_clean()

    def test_stage_rejects_unit_for_association_wide_leadership(self):
        _, version = self.create_definition()
        stage = WorkflowStage(
            version=version,
            position=1,
            name="تأیید رئیس",
            assignee_role=WorkflowStage.AssigneeRole.PRESIDENT,
            target_unit=self.unit_one,
            allowed_actions=[WorkflowStage.Action.APPROVE],
        )
        with self.assertRaises(ValidationError):
            stage.full_clean()

    def test_publish_requires_contiguous_stage_order(self):
        definition, version = self.create_definition()
        self.add_unit_stage(version, position=1)
        self.add_unit_stage(version, position=3, unit=self.unit_two, name="بررسی حقوقی")

        with self.assertRaises(ValidationError):
            publish_workflow_version(
                definition_id=definition.pk,
                version_id=version.pk,
                actor=self.admin,
            )

        version.refresh_from_db()
        self.assertEqual(version.status, WorkflowVersion.Status.DRAFT)

    def test_published_version_is_immutable_and_new_version_is_cloned(self):
        definition, first = self.create_definition()
        first_stage = self.add_unit_stage(first)
        first = publish_workflow_version(
            definition_id=definition.pk,
            version_id=first.pk,
            actor=self.admin,
        )

        first_stage.name = "تغییر غیرمجاز"
        with self.assertRaises(ValidationError):
            first_stage.save()

        second = clone_workflow_version(
            definition_id=definition.pk,
            source_version_id=first.pk,
            actor=self.admin,
            change_note="تغییر مسئول بررسی",
        )
        cloned_stage = second.stages.get()
        cloned_stage.name = "بررسی اولیه اصلاح‌شده"
        cloned_stage.save()

        second = publish_workflow_version(
            definition_id=definition.pk,
            version_id=second.pk,
            actor=self.admin,
        )

        first.refresh_from_db()
        first_stage.refresh_from_db()
        self.assertEqual(first.status, WorkflowVersion.Status.RETIRED)
        self.assertEqual(first_stage.name, "بررسی دبیرخانه")
        self.assertEqual(second.status, WorkflowVersion.Status.ACTIVE)
        self.assertEqual(second.version_number, 2)

    def test_registered_letter_keeps_the_exact_workflow_version(self):
        definition, version = self.create_definition()
        stage = self.add_unit_stage(version)
        version = publish_workflow_version(
            definition_id=definition.pk,
            version_id=version.pk,
            actor=self.admin,
        )
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="WF-1405-0001",
            subject="نامه آزمایشی",
            sender_name="مرجع آزمایشی",
            created_by=self.admin,
            registered_by=self.admin,
        )

        run = start_letter_workflow_if_configured(letter=letter, actor=self.admin)
        self.assertIsNotNone(run)
        self.assertEqual(run.version_id, version.pk)
        self.assertEqual(run.current_stage_id, stage.pk)
        self.assertEqual(run.status, WorkflowRun.Status.RUNNING)

        second = clone_workflow_version(
            definition_id=definition.pk,
            source_version_id=version.pk,
            actor=self.admin,
            change_note="نسخه بعدی",
        )
        self.add_unit_stage(second, position=2, unit=self.unit_two, name="مرحله تکمیلی")
        publish_workflow_version(
            definition_id=definition.pk,
            version_id=second.pk,
            actor=self.admin,
        )

        run.refresh_from_db()
        self.assertEqual(run.version_id, version.pk)
        self.assertEqual(run.current_stage_id, stage.pk)
        self.assertEqual(run.version.status, WorkflowVersion.Status.RETIRED)


class ExtensibleWorkflowConfigurationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="workflow-v2-admin",
            email="workflow-v2-admin@example.test",
            password="Strong-Test-Password-123!",
        )
        self.association = Association.objects.create(
            name="کانون آزمایشی نسخه دوم", code="workflow-v2-test", is_active=True
        )
        self.unit_one = OrganizationalUnit.objects.create(
            association=self.association, name="دبیرخانه", code="secretariat", is_active=True
        )
        self.unit_two = OrganizationalUnit.objects.create(
            association=self.association, name="واحد حقوقی", code="legal", is_active=True
        )

    def create_definition(self):
        return create_workflow_definition(
            association_id=self.association.pk,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش نامه وارده",
            actor=self.admin,
        )

    def add_stage(self, version, *, unit=None, name="بررسی دبیرخانه"):
        return WorkflowStage.objects.create(
            version=version,
            position=1,
            name=name,
            assignee_role=WorkflowStage.AssigneeRole.UNIT_MANAGER,
            target_unit=unit or self.unit_one,
            allowed_actions=[WorkflowStage.Action.APPROVE, WorkflowStage.Action.REFER],
        )

    def _new_active_employee(self, username, employee_number, unit):
        employee = User.objects.create_user(username=username, password="Strong-Test-Password-123!")
        employee.groups.add(Group.objects.get_or_create(name="Employees")[0])
        membership = StaffMembership.objects.create(
            user=employee,
            association=self.association,
            employee_number=employee_number,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(membership=membership, unit=unit, is_active=True)
        return employee, membership

    def test_new_organizational_unit_appears_without_code_change(self):
        new_unit = OrganizationalUnit.objects.create(
            association=self.association, name="فناوری اطلاعات", code="it", is_active=True
        )
        form = WorkflowStageForm(association=self.association)
        self.assertIn(new_unit, list(form.fields["target_unit"].queryset))

    def test_specific_employee_stage_is_valid_for_active_member_of_selected_unit(self):
        _employee, membership = self._new_active_employee("wf-specific-employee", "WF-SPEC-1", self.unit_two)
        _definition, version = self.create_definition()
        stage = WorkflowStage(
            version=version,
            position=1,
            name="بررسی توسط کارمند مشخص",
            assignee_role=WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE,
            target_unit=self.unit_two,
            target_membership=membership,
            allowed_actions=[WorkflowStage.Action.APPROVE],
        )
        stage.full_clean()

    def test_specific_employee_must_belong_to_selected_unit(self):
        _employee, membership = self._new_active_employee("wf-wrong-unit", "WF-WRONG-1", self.unit_one)
        _definition, version = self.create_definition()
        stage = WorkflowStage(
            version=version,
            position=1,
            name="بررسی توسط کارمند مشخص",
            assignee_role=WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE,
            target_unit=self.unit_two,
            target_membership=membership,
            allowed_actions=[WorkflowStage.Action.APPROVE],
        )
        with self.assertRaises(ValidationError):
            stage.full_clean()

    def test_second_workflow_of_same_direction_requires_selection_key(self):
        first, _ = self.create_definition()
        self.assertTrue(first.is_default)
        with self.assertRaises(ValidationError):
            create_workflow_definition(
                association_id=self.association.pk,
                direction=WorkflowDefinition.Direction.INCOMING,
                name="گردش کار دوم",
                actor=self.admin,
            )
        second, _ = create_workflow_definition(
            association_id=self.association.pk,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار حقوقی",
            selection_key="legal_review",
            actor=self.admin,
        )
        self.assertEqual(second.selection_key, "legal_review")
        self.assertFalse(second.is_default)

    def test_only_one_default_workflow_per_direction(self):
        first, _ = self.create_definition()
        second, _ = create_workflow_definition(
            association_id=self.association.pk,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار حقوقی",
            selection_key="legal_review",
            actor=self.admin,
        )
        second.is_default = True
        with self.assertRaises(ValidationError):
            second.full_clean()
        self.assertTrue(first.is_default)

    def test_legacy_active_workflow_remains_default_when_adding_second_workflow(self):
        first, first_version = self.create_definition()
        self.add_stage(first_version)
        publish_workflow_version(definition_id=first.pk, version_id=first_version.pk, actor=self.admin)
        # Simulate a row created before is_default was introduced by the migration.
        WorkflowDefinition.objects.filter(pk=first.pk).update(is_default=False)

        second, _ = create_workflow_definition(
            association_id=self.association.pk,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار دوم",
            selection_key="legal_review",
            actor=self.admin,
        )
        first.refresh_from_db()
        self.assertTrue(first.is_default)
        self.assertFalse(second.is_default)

    def test_default_can_be_switched_to_another_published_workflow(self):
        first, first_version = self.create_definition()
        self.add_stage(first_version)
        publish_workflow_version(definition_id=first.pk, version_id=first_version.pk, actor=self.admin)

        second, second_version = create_workflow_definition(
            association_id=self.association.pk,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار حقوقی",
            selection_key="legal_review",
            actor=self.admin,
        )
        self.add_stage(second_version, unit=self.unit_two, name="بررسی حقوقی")
        publish_workflow_version(definition_id=second.pk, version_id=second_version.pk, actor=self.admin)
        set_workflow_default(definition_id=second.pk, actor=self.admin)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

    def test_disabling_default_workflow_releases_default_slot(self):
        definition, version = self.create_definition()
        self.add_stage(version)
        publish_workflow_version(definition_id=definition.pk, version_id=version.pk, actor=self.admin)
        from .workflow_services import set_workflow_enabled
        set_workflow_enabled(definition_id=definition.pk, enabled=False, actor=self.admin)
        definition.refresh_from_db()
        self.assertFalse(definition.is_enabled)
        self.assertFalse(definition.is_default)

    def test_admin_leadership_role_is_explicit_dropdown(self):
        from apps.organizations.leadership_admin_forms import (
            AssociationLeadershipAssignmentAdminForm,
        )

        role_field = AssociationLeadershipAssignmentAdminForm.base_fields["role"]

        self.assertIsInstance(role_field.widget, forms.Select)
        self.assertEqual(
            tuple(role_field.choices),
            (
                (
                    AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
                    "مدیر داخلی",
                ),
            ),
        )
        self.assertNotIn(
            AssociationLeadershipAssignment.Role.PRESIDENT,
            dict(role_field.choices),
        )

    def test_default_workflow_is_selected_automatically_when_multiple_exist(self):
        first, first_version = self.create_definition()
        first_stage = self.add_stage(first_version, name="مرحله پیش‌فرض")
        first_version = publish_workflow_version(definition_id=first.pk, version_id=first_version.pk, actor=self.admin)
        second, second_version = create_workflow_definition(
            association_id=self.association.pk,
            direction=WorkflowDefinition.Direction.INCOMING,
            name="گردش کار حقوقی",
            selection_key="legal_review",
            actor=self.admin,
        )
        second_stage = self.add_stage(second_version, unit=self.unit_two, name="مرحله حقوقی")
        second_version = publish_workflow_version(definition_id=second.pk, version_id=second_version.pk, actor=self.admin)

        letter_default = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="WF-V2-DEFAULT-1",
            subject="نامه پیش‌فرض",
            sender_name="مرجع آزمایشی",
            created_by=self.admin,
            registered_by=self.admin,
        )
        letter_specific = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="WF-V2-KEY-1",
            subject="نامه حقوقی",
            sender_name="مرجع آزمایشی",
            created_by=self.admin,
            registered_by=self.admin,
        )
        run_default = start_letter_workflow_if_configured(letter=letter_default, actor=self.admin)
        run_specific = start_letter_workflow_if_configured(
            letter=letter_specific, actor=self.admin, workflow_key="legal_review"
        )
        self.assertEqual(run_default.version_id, first_version.pk)
        self.assertEqual(run_default.current_stage_id, first_stage.pk)
        self.assertEqual(run_specific.version_id, second_version.pk)
        self.assertEqual(run_specific.current_stage_id, second_stage.pk)
