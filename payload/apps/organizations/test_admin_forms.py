from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.members.models import MemberProfile

from .appointment_admin_forms import (
    OrganizationalAppointmentAdminForm,
    OrganizationalPositionAdminForm,
)
from .appointment_models import MemberAssociationMembership, OrganizationalPosition
from .models import Association, OrganizationalUnit, StaffMembership
from .organizational_unit_admin_forms import OrganizationalUnitAdminForm


User = get_user_model()


class OrganizationalUnitAdminFormTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(
            name="کانون آزمایشی",
            code="ADMIN-UNIT",
        )
        self.parent = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )

    def test_single_active_association_is_preselected_and_parent_is_available(self):
        form = OrganizationalUnitAdminForm()

        self.assertEqual(form.initial.get("association"), self.association.pk)
        self.assertIn(self.parent, form.fields["parent"].queryset)
        self.assertIn("واحد ریشه", form.fields["parent"].empty_label)

    def test_parent_queryset_is_scoped_to_selected_association(self):
        other_association = Association.objects.create(
            name="کانون دیگر",
            code="ADMIN-UNIT-OTHER",
        )
        other_parent = OrganizationalUnit.objects.create(
            association=other_association,
            name="واحد دیگر",
            code="other-unit",
        )

        form = OrganizationalUnitAdminForm(
            data={
                "association": str(self.association.pk),
                "name": "واحد جدید",
                "code": "new-unit",
                "unit_type": OrganizationalUnit.UnitType.DEPARTMENT,
                "parent": str(self.parent.pk),
                "is_active": "on",
                "is_routable": "on",
            }
        )

        parent_ids = set(form.fields["parent"].queryset.values_list("pk", flat=True))
        self.assertIn(self.parent.pk, parent_ids)
        self.assertNotIn(other_parent.pk, parent_ids)

    def test_edit_form_excludes_self_and_descendants_from_parent_choices(self):
        child = OrganizationalUnit.objects.create(
            association=self.association,
            name="بایگانی",
            code="archive",
            parent=self.parent,
        )
        grandchild = OrganizationalUnit.objects.create(
            association=self.association,
            name="بایگانی محرمانه",
            code="archive-private",
            parent=child,
        )

        form = OrganizationalUnitAdminForm(instance=self.parent)
        parent_ids = set(form.fields["parent"].queryset.values_list("pk", flat=True))

        self.assertNotIn(self.parent.pk, parent_ids)
        self.assertNotIn(child.pk, parent_ids)
        self.assertNotIn(grandchild.pk, parent_ids)


class OrganizationalAppointmentAdminFormTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.association = Association.objects.create(
            name="کانون آزمایشی",
            code="ADMIN-APPOINTMENT",
        )
        self.employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)

        self.staff_user = User.objects.create_user(
            username="admin_appointment_staff",
            password="test-password",
            first_name="کارمند",
            last_name="آزمایشی",
        )
        self.staff_user.groups.add(self.employee_group)
        self.staff = StaffMembership.objects.create(
            user=self.staff_user,
            association=self.association,
            joined_at=self.today,
        )

        self.lawyer_user = User.objects.create_user(
            username="admin_appointment_lawyer",
            password="test-password",
        )
        self.profile = MemberProfile.objects.create(
            user=self.lawyer_user,
            first_name="وکیل",
            last_name="آزمایشی",
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
        )
        self.member = MemberAssociationMembership.objects.create(
            member_profile=self.profile,
            association=self.association,
            started_at=self.today,
        )

        self.member_only = OrganizationalPosition.objects.create(
            association=self.association,
            code="admin_member_only",
            title="رئیس کمیسیون",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=False,
        )
        self.staff_position = OrganizationalPosition.objects.create(
            association=self.association,
            code="admin_staff_role",
            title="مدیر داخلی",
            scope=OrganizationalPosition.Scope.ASSOCIATION,
            allow_members=False,
            eligible_member_types=[],
            allow_staff=True,
        )

    def test_staff_selection_only_accepts_staff_eligible_positions(self):
        form = OrganizationalAppointmentAdminForm(data={
            "association": str(self.association.pk),
            "person_type": "staff",
            "position": str(self.member_only.pk),
            "unit": "",
            "member_association_membership": "",
            "staff_membership": str(self.staff.pk),
            "started_at": self.today.isoformat(),
            "notes": "",
        })

        self.assertFalse(form.is_valid())
        self.assertIn("position", form.errors)

    def test_staff_can_select_staff_eligible_position(self):
        form = OrganizationalAppointmentAdminForm(data={
            "association": str(self.association.pk),
            "person_type": "staff",
            "position": str(self.staff_position.pk),
            "unit": "",
            "member_association_membership": "",
            "staff_membership": str(self.staff.pk),
            "started_at": self.today.isoformat(),
            "notes": "",
        })

        self.assertTrue(form.is_valid(), form.errors)

    def test_member_selection_accepts_member_only_position(self):
        form = OrganizationalAppointmentAdminForm(data={
            "association": str(self.association.pk),
            "person_type": "member",
            "position": str(self.member_only.pk),
            "unit": "",
            "member_association_membership": str(self.member.pk),
            "staff_membership": "",
            "started_at": self.today.isoformat(),
            "notes": "",
        })

        self.assertTrue(form.is_valid(), form.errors)

    def test_position_definition_uses_checkbox_choices_not_raw_json(self):
        form = OrganizationalPositionAdminForm()
        self.assertEqual(list(form.fields["eligible_member_types"].choices), [
            ("lawyer", "وکیل"),
            ("trainee", "کارآموز"),
        ])
        self.assertEqual(form.fields["eligible_member_types"].widget.__class__.__name__, "CheckboxSelectMultiple")
