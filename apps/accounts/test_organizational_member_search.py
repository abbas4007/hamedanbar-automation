from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from apps.members.models import MemberProfile
from apps.organizations.appointment_models import MemberAssociationMembership
from apps.organizations.models import Association

User = get_user_model()


class OrganizationalMemberSearchTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(name="کانون آزمایشی", code="test-bar")
        self.staff = User.objects.create_user(username="org-search-staff", password="test-pass-123")
        permission = Permission.objects.get(
            content_type__app_label="organizations",
            codename="assign_organizational_appointments",
        )
        self.staff.user_permissions.add(permission)
        self.client.force_login(self.staff)
        self.member_user = User.objects.create_user(username="member-search-1", password="member-pass-123")
        self.profile = MemberProfile.objects.create(
            user=self.member_user,
            first_name="علی",
            last_name="رضایی",
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="123456",
        )
        self.membership = MemberAssociationMembership.objects.create(
            member_profile=self.profile,
            association=self.association,
        )
        self.url = reverse("accounts:staff_org_member_search")

    def test_search_by_license_number_accepts_persian_digits(self):
        response = self.client.get(self.url, {"q": "۱۲۳۴۵۶", "association": self.association.pk})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([item["id"] for item in payload["results"]], [self.membership.pk])
        self.assertIn("123456", payload["results"][0]["detail"])

    def test_search_by_first_and_last_name(self):
        response = self.client.get(self.url, {"q": "علی رضایی", "association": self.association.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()["results"]], [self.membership.pk])

    def test_search_is_scoped_to_selected_association(self):
        other = Association.objects.create(name="کانون دیگر", code="other-bar")
        other_user = User.objects.create_user(username="member-search-2", password="member-pass-123")
        other_profile = MemberProfile.objects.create(
            user=other_user,
            first_name="علی",
            last_name="رضایی",
            member_type=MemberProfile.MemberType.TRAINEE,
            license_number="987654",
        )
        other_membership = MemberAssociationMembership.objects.create(
            member_profile=other_profile,
            association=other,
        )
        response = self.client.get(self.url, {"q": "علی رضایی", "association": self.association.pk})
        result_ids = [item["id"] for item in response.json()["results"]]
        self.assertIn(self.membership.pk, result_ids)
        self.assertNotIn(other_membership.pk, result_ids)

    def test_search_excludes_inactive_profiles(self):
        self.profile.membership_status = MemberProfile.MembershipStatus.SUSPENDED
        self.profile.save(update_fields=("membership_status",))
        response = self.client.get(self.url, {"q": "123456", "association": self.association.pk})
        self.assertEqual(response.json()["results"], [])

    def test_search_requires_permission(self):
        user = User.objects.create_user(username="no-org-search", password="test-pass-123")
        self.client.force_login(user)
        response = self.client.get(self.url, {"q": "123456", "association": self.association.pk})
        self.assertEqual(response.status_code, 403)

    def test_search_requires_two_characters(self):
        response = self.client.get(self.url, {"q": "1", "association": self.association.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"], [])

    def test_malformed_member_id_does_not_crash_form_initialization(self):
        from apps.organizations.appointment_admin_forms import OrganizationalAppointmentAdminForm

        form = OrganizationalAppointmentAdminForm(data={"member_association_membership": "not-an-id"})
        self.assertFalse(form.is_valid())

    def test_staff_form_uses_search_widget_and_combines_existing_media(self):
        from django import forms
        from apps.accounts.staff_organization_forms import OrganizationalAppointmentManagementForm

        form = OrganizationalAppointmentManagementForm()
        self.assertIsInstance(
            form.fields["member_association_membership"].widget,
            forms.HiddenInput,
        )
        self.assertIn("accounts/js/organizational_member_search.js", form.media._js)
        self.assertIn("organizations/js/organizational_appointment_admin.js", form.media._js)

    # HMB_ORG_MEMBER_APPOINTMENT_MULTISELECT_V5 regression coverage.
    def test_staff_form_exposes_multiple_hidden_member_selection(self):
        from django import forms
        from apps.accounts.staff_organization_forms import OrganizationalAppointmentManagementForm

        form = OrganizationalAppointmentManagementForm()
        self.assertIn("member_association_memberships", form.fields)
        self.assertIsInstance(form.fields["member_association_memberships"], forms.ModelMultipleChoiceField)
        self.assertIsInstance(form.fields["member_association_memberships"].widget, forms.MultipleHiddenInput)
        self.assertTrue(form.fields["member_association_memberships"].required)

    def test_multiple_membership_ids_are_validated_against_active_member_queryset(self):
        from apps.accounts.staff_organization_forms import OrganizationalAppointmentManagementForm

        second_user = User.objects.create_user(username="member-search-second", password="member-pass-123")
        second_profile = MemberProfile.objects.create(
            user=second_user,
            first_name="مریم",
            last_name="محمدی",
            member_type=MemberProfile.MemberType.TRAINEE,
            license_number="654321",
        )
        second_membership = MemberAssociationMembership.objects.create(
            member_profile=second_profile,
            association=self.association,
        )
        form = OrganizationalAppointmentManagementForm(data={
            "association": str(self.association.pk),
            "member_association_membership": str(self.membership.pk),
            "member_association_memberships": [str(self.membership.pk), str(second_membership.pk)],
        })
        field = form.fields["member_association_memberships"]
        selected = field.clean([str(self.membership.pk), str(second_membership.pk)])
        self.assertEqual({item.pk for item in selected}, {self.membership.pk, second_membership.pk})

    def test_multi_member_form_rejects_membership_from_another_association(self):
        from apps.accounts.staff_organization_forms import OrganizationalAppointmentManagementForm
        from django.core.exceptions import ValidationError

        other_association = Association.objects.create(name="کانون دوم", code="second-bar")
        other_user = User.objects.create_user(username="member-search-other", password="member-pass-123")
        other_profile = MemberProfile.objects.create(
            user=other_user,
            first_name="رضا",
            last_name="احمدی",
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="777777",
        )
        other_membership = MemberAssociationMembership.objects.create(
            member_profile=other_profile,
            association=other_association,
        )
        form = OrganizationalAppointmentManagementForm(data={"association": str(self.association.pk)})
        with self.assertRaises(ValidationError):
            form.fields["member_association_memberships"].clean([str(other_membership.pk)])

