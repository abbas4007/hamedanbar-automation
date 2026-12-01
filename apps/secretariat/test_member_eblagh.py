from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from tempfile import TemporaryDirectory

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MEMBERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.secretariat.member_delivery_services import send_registered_letter_to_member
from apps.secretariat.models import Delivery, DeliveryEvent, Letter, LetterAttachment

User = get_user_model()


class MemberEblaghFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.association = Association.objects.create(
            name="کانون آزمایشی ابلاغ اعضا",
            code="MEMBER-EBLAGH",
        )
        cls.secretariat = OrganizationalUnit.objects.create(
            association=cls.association,
            name="دبیرخانه",
            code="secretariat",
        )
        cls.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )
        cls.members_group, _ = Group.objects.get_or_create(
            name=MEMBERS_GROUP_NAME
        )

        cls.manager = User.objects.create_user(
            username="member_eblagh_manager",
            password="test-password",
        )
        cls.manager.groups.add(cls.employee_group)
        membership = StaffMembership.objects.create(
            user=cls.manager,
            association=cls.association,
            employee_number="M-EB-001",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_primary=True,
            is_active=True,
        )

        cls.regular_staff = User.objects.create_user(
            username="member_eblagh_staff",
            password="test-password",
        )
        cls.regular_staff.groups.add(cls.employee_group)
        staff_membership = StaffMembership.objects.create(
            user=cls.regular_staff,
            association=cls.association,
            employee_number="M-EB-002",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=staff_membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

        cls.member_one = User.objects.create_user(
            username="member_eblagh_one",
            password="test-password",
            first_name="وکیل",
            last_name="اول",
        )
        cls.member_two = User.objects.create_user(
            username="member_eblagh_two",
            password="test-password",
            first_name="وکیل",
            last_name="دوم",
        )
        cls.member_one.groups.add(cls.members_group)
        cls.member_two.groups.add(cls.members_group)
        cls.profile_one, _ = MemberProfile.objects.get_or_create(
            user = cls.member_one,
            defaults = {
                "first_name" : cls.member_one.first_name,
                "last_name" : cls.member_one.last_name,
                "license_number" : "HAM-1001",
            },
        )

        cls.profile_two, _ = MemberProfile.objects.get_or_create(
            user = cls.member_two,
            defaults = {
                "first_name" : cls.member_two.first_name,
                "last_name" : cls.member_two.last_name,
                "license_number" : "HAM-2002",
            },
        )

        cls.letter = Letter.objects.create(
            association=cls.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="1405/EB/1001",
            subject="ابلاغ آزمایشی عضو",
            body="متن آزمایشی ابلاغ",
            sender_name="مرجع آزمایشی",
            created_by=cls.manager,
            registered_by=cls.manager,
            registered_at=timezone.now(),
        )
        cls.parent_delivery = Delivery.objects.create(
            letter=cls.letter,
            recipient_unit=cls.secretariat,
            assigned_by=cls.manager,
            status=Delivery.Status.PENDING,
        )

    def _send_to(self, profile):
        return send_registered_letter_to_member(
            parent_delivery_id=self.parent_delivery.pk,
            member_profile_id=profile.pk,
            actor=self.manager,
        )

    def test_secretariat_manager_can_send_registered_letter_to_member(self):
        delivery = self._send_to(self.profile_one)

        self.assertEqual(delivery.recipient_user_id, self.member_one.pk)
        self.assertIsNone(delivery.recipient_unit_id)
        self.assertEqual(delivery.parent_delivery_id, self.parent_delivery.pk)
        self.assertEqual(delivery.status, Delivery.Status.PENDING)
        self.parent_delivery.refresh_from_db()
        self.assertEqual(self.parent_delivery.status, Delivery.Status.FORWARDED)
        self.assertTrue(
            delivery.events.filter(event_type=DeliveryEvent.Type.CREATED).exists()
        )

    def test_active_secretariat_employee_can_send_non_confidential_notice(self):
        delivery = send_registered_letter_to_member(
            parent_delivery_id=self.parent_delivery.pk,
            member_profile_id=self.profile_one.pk,
            actor=self.regular_staff,
        )
        self.assertEqual(delivery.recipient_user_id, self.member_one.pk)
        self.assertEqual(delivery.assigned_by_id, self.regular_staff.pk)

    def test_duplicate_send_to_same_member_from_same_parent_is_rejected(self):
        self._send_to(self.profile_one)
        with self.assertRaises(ValidationError):
            self._send_to(self.profile_one)

    def test_member_inbox_contains_only_deliveries_addressed_to_current_member(self):
        own_delivery = self._send_to(self.profile_one)
        self._send_to(self.profile_two)

        self.client.force_login(self.member_one)
        response = self.client.get(reverse("accounts:lawyer_inbox"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ابلاغ آزمایشی عضو")
        self.assertEqual(response.context["total_count"], 1)

    def test_opening_notice_records_read_receipt_and_view_event(self):
        delivery = self._send_to(self.profile_one)
        self.client.force_login(self.member_one)

        response = self.client.get(
            reverse("accounts:lawyer_delivery_detail", args=(delivery.pk,))
        )

        self.assertEqual(response.status_code, 200)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.READ)
        self.assertIsNotNone(delivery.received_at)
        self.assertIsNotNone(delivery.read_at)
        self.assertTrue(
            delivery.events.filter(event_type=DeliveryEvent.Type.RECEIVED).exists()
        )
        self.assertTrue(
            delivery.events.filter(event_type=DeliveryEvent.Type.VIEWED).exists()
        )

    def test_member_cannot_open_another_members_notice(self):
        other_delivery = self._send_to(self.profile_two)
        self.client.force_login(self.member_one)

        response = self.client.get(
            reverse("accounts:lawyer_delivery_detail", args=(other_delivery.pk,)),
            follow=False,
        )
        self.assertEqual(response.status_code, 404)

    def test_staff_without_member_profile_cannot_open_member_portal(self):
        self.client.force_login(self.manager)
        self.client.raise_request_exception = False
        response = self.client.get(reverse("accounts:lawyer_dashboard"))
        self.assertEqual(response.status_code, 403)
    def test_member_search_finds_by_first_name_and_returns_membership_number(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("secretariat:member_search", args=(self.parent_delivery.pk,)),
            {"q": "وکیل"},
        )

        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["membership_number"], "HAM-1001")
        self.assertIn("name", results[0])

    def test_member_search_finds_by_membership_or_license_number(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("secretariat:member_search", args=(self.parent_delivery.pk,)),
            {"q": "HAM-2002"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in response.json()["results"]],
            [self.profile_two.pk],
        )

    def test_member_search_supports_full_name_tokens(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("secretariat:member_search", args=(self.parent_delivery.pk,)),
            {"q": "وکیل دوم"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in response.json()["results"]],
            [self.profile_two.pk],
        )

    def test_send_form_uses_search_picker_not_a_full_member_select(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("secretariat:send_to_member", args=(self.parent_delivery.pk,))
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="member-search"')
        self.assertContains(response, "شماره پروانه/عضویت")
        self.assertNotContains(response, '<select name="member_profile"', html=False)

    def test_member_search_requires_active_secretariat_assignment(self):
        unauthorized = User.objects.create_user(
            username="member_search_unauthorized",
            password="test-password",
        )
        self.client.force_login(unauthorized)
        self.client.raise_request_exception = False

        response = self.client.get(
            reverse("secretariat:member_search", args=(self.parent_delivery.pk,)),
            {"q": "وکیل"},
        )

        self.assertEqual(response.status_code, 403)



    def test_member_search_normalizes_persian_digits_for_license_number(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("secretariat:member_search", args=(self.parent_delivery.pk,)),
            {"q": "۲۰۰۲"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in response.json()["results"]],
            [self.profile_two.pk],
        )

    def test_member_download_of_missing_physical_file_returns_404_without_audit(self):
        delivery = self._send_to(self.profile_one)
        self.client.force_login(self.member_one)
        read_response = self.client.get(
            reverse("accounts:lawyer_delivery_detail", args=(delivery.pk,))
        )
        self.assertEqual(read_response.status_code, 200)

        with TemporaryDirectory() as media_root, TemporaryDirectory() as private_root, override_settings(MEDIA_ROOT=media_root, PRIVATE_MEDIA_ROOT=private_root):
            attachment = LetterAttachment.objects.create(
                letter=delivery.letter,
                file="letters/missing/member-not-present.pdf",
                original_name="member-not-present.pdf",
                uploaded_by=self.manager,
            )
            self.client.raise_request_exception = False
            response = self.client.post(
                reverse(
                    "accounts:lawyer_attachment_download",
                    kwargs={"delivery_id": delivery.pk, "attachment_id": attachment.pk},
                )
            )
            self.assertEqual(response.status_code, 404)
            self.assertFalse(
                delivery.events.filter(
                    event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
                    actor=self.member_one,
                    metadata__attachment_id=attachment.pk,
                ).exists()
            )

    def test_member_search_returns_trainee_type(self) :
        trainee_user = User.objects.create_user(
            username = "member_eblagh_trainee",
            password = "test-password",
        )
        trainee_user.groups.add(self.members_group)

        trainee_profile = MemberProfile.objects.create(
            user = trainee_user,
            first_name = "کارآموز",
            last_name = "سوم",
            license_number = "HAM-3003",
            member_type = MemberProfile.MemberType.TRAINEE,
        )

        self.client.force_login(self.manager)

        response = self.client.get(
            reverse(
                "secretariat:member_search",
                args = (self.parent_delivery.pk,),
            ),
            {"q" : "کارآموز سوم"},
        )

        self.assertEqual(response.status_code, 200)

        results = response.json()["results"]

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], trainee_profile.pk)
        self.assertEqual(results[0]["member_type"], "کارآموز")