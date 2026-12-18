from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME, MEMBERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .forms import RouteDeliveryForm
from .models import Delivery, Letter, OnlineRequest

User = get_user_model()


@override_settings(ROOT_URLCONF="apps.secretariat.test_urls")
class SecretariatInboxPresentationTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(name="کانون آزمون رابط کاربری", code="INBOX-UI")
        self.unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )
        group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.user = User.objects.create_user(username="inbox-ui-user", password="test-password")
        self.user.groups.add(group)
        membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=self.unit,
            title="کارشناس دبیرخانه",
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(self.user)


    def create_online_request(self, *, status=OnlineRequest.Status.SUBMITTED, assigned_to=None, registered_letter=None):
        member_group, _ = Group.objects.get_or_create(name=MEMBERS_GROUP_NAME)
        member_user = User.objects.create_user(
            username=f"inbox-member-{User.objects.count()}",
            password="test-password",
        )
        member_user.groups.add(member_group)
        profile = MemberProfile.objects.create(
            user=member_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number=f"INBOX-LIC-{User.objects.count()}",
        )
        return OnlineRequest.objects.create(
            association=self.association,
            member_profile=profile,
            assigned_to=assigned_to or self.user,
            assigned_at=timezone.now() if (assigned_to or self.user) else None,
            subject="درخواست برخط آزمون کارتابل",
            body_html="<p>متن درخواست آزمایشی</p>",
            status=status,
            registered_letter=registered_letter,
        )

    def test_assigned_online_request_is_visible_in_the_same_inbox(self):
        online_request = self.create_online_request()

        response = self.client.get(reverse("secretariat:inbox"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "کارتابل مکاتبات")
        self.assertContains(response, "درخواست برخط آزمون کارتابل")
        self.assertContains(response, online_request.reference_code)
        self.assertContains(
            response,
            reverse("secretariat:online_request_detail", args=[online_request.pk]),
        )
        self.assertContains(response, "بررسی درخواست")

    def test_returned_request_is_not_in_action_box_but_is_in_history(self):
        online_request = self.create_online_request(
            status=OnlineRequest.Status.RETURNED,
        )

        action_response = self.client.get(reverse("secretariat:inbox"))
        history_response = self.client.get(
            reverse("secretariat:inbox"),
            {"box": "history"},
        )

        self.assertNotContains(action_response, online_request.subject)
        self.assertContains(history_response, online_request.subject)

    def test_registered_request_is_represented_by_its_letter_not_a_duplicate_row(self):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="INBOX-REG-ONLINE-01",
            subject="نامه حاصل از درخواست برخط",
            sender_name="وکیل آزمایشی",
            created_by=self.user,
            registered_by=self.user,
            registered_at=timezone.now(),
        )
        online_request = self.create_online_request(
            status=OnlineRequest.Status.REGISTERED,
            registered_letter=letter,
        )
        letter.sender_reference_number = online_request.reference_code
        letter.save(update_fields=("sender_reference_number",))
        Delivery.objects.create(
            letter=letter,
            recipient_unit=self.unit,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )

        response = self.client.get(
            reverse("secretariat:inbox"),
            {"box": "history"},
        )

        self.assertContains(response, "نامه حاصل از درخواست برخط")
        self.assertEqual(
            response.content.decode("utf-8").count(online_request.reference_code),
            1,
        )

    def test_finance_employee_does_not_see_another_users_online_request(self):
        online_request = self.create_online_request()
        finance_unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="امور مالی",
            code="finance",
        )
        finance_user = User.objects.create_user(
            username="inbox-finance-user",
            password="test-password",
        )
        finance_user.groups.add(Group.objects.get(name=EMPLOYEES_GROUP_NAME))
        membership = StaffMembership.objects.create(
            user=finance_user,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=finance_unit,
            title="کارشناس مالی",
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(finance_user)

        response = self.client.get(reverse("secretariat:inbox"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, online_request.subject)
        self.assertNotContains(response, online_request.reference_code)

    def test_association_leadership_can_monitor_requests_without_gaining_processing_access(self):
        online_request = self.create_online_request()
        manager_group, _ = Group.objects.get_or_create(name=MANAGERS_GROUP_NAME)
        manager = User.objects.create_user(
            username="inbox-readonly-manager",
            password="test-password",
        )
        manager.groups.add(manager_group)
        membership = StaffMembership.objects.create(
            user=manager,
            association=self.association,
            status=StaffMembership.Status.ACTIVE,
        )
        AssociationLeadershipAssignment.objects.create(
            association=self.association,
            membership=membership,
            role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        )
        self.client.force_login(manager)

        response = self.client.get(reverse("secretariat:inbox"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, online_request.subject)
        self.assertContains(response, "مشاهده پرونده")
        self.assertNotContains(response, "بررسی درخواست")
        self.assertNotContains(response, "ثبت و ارجاع نامه")

    def test_unified_inbox_keeps_confidential_delivery_hidden_from_regular_unit_staff(self):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            confidentiality=Letter.Confidentiality.CONFIDENTIAL,
            registration_number="INBOX-CONFIDENTIAL-01",
            subject="نامه محرمانه نباید در کارتابل کارمند عادی دیده شود",
            sender_name="مرجع محرمانه",
            created_by=self.user,
            registered_by=self.user,
            registered_at=timezone.now(),
        )
        Delivery.objects.create(
            letter=letter,
            recipient_unit=self.unit,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )

        response = self.client.get(reverse("secretariat:inbox"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, letter.subject)
        self.assertNotContains(response, letter.registration_number)

    def test_inbox_uses_rich_staff_layout_and_shows_priority(self):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            priority=Letter.Priority.URGENT,
            registration_number="INBOX-1405-01",
            subject="نامه آزمایشی با اولویت فوری",
            sender_name="مرجع آزمایشی",
            created_by=self.user,
            registered_by=self.user,
            registered_at=timezone.now(),
        )
        Delivery.objects.create(
            letter=letter,
            recipient_unit=self.unit,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )

        response = self.client.get(reverse("secretariat:inbox"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "staff-inbox")
        self.assertContains(response, "staff-inbox.css")
        self.assertContains(response, "نامه و مشخصات")
        self.assertContains(response, "شماره پرونده/پروانه وکیل")
        self.assertContains(response, "اولویت و وضعیت")
        self.assertContains(response, "INBOX-1405-01")
        self.assertContains(response, "فوری")


    def test_unit_appointee_gets_only_their_unit_inbox_and_cannot_route_as_manager(self):
        commission_root = OrganizationalUnit.objects.create(
            association=self.association,
            name="کمیسیون‌ها",
            code="commissions-test",
            unit_type=OrganizationalUnit.UnitType.COMMISSION,
            is_routable=False,
        )
        commission = OrganizationalUnit.objects.create(
            association=self.association,
            name="کمیسیون حمایت",
            code="commission-support-test",
            unit_type=OrganizationalUnit.UnitType.COMMISSION,
            parent=commission_root,
            is_routable=True,
        )
        finance = OrganizationalUnit.objects.create(
            association=self.association,
            name="امور مالی",
            code="finance-test",
            unit_type=OrganizationalUnit.UnitType.DEPARTMENT,
        )

        member_user = User.objects.create_user(
            username="commission-appointee",
            password="test-password",
        )
        profile = MemberProfile.objects.create(
            user=member_user,
            member_type=MemberProfile.MemberType.LAWYER,
            membership_status=MemberProfile.MembershipStatus.ACTIVE,
            license_number="APP-1001",
        )
        member_bar = MemberAssociationMembership.objects.create(
            member_profile=profile,
            association=self.association,
        )
        position = OrganizationalPosition.objects.create(
            association=self.association,
            title="عضو کمیسیون حمایت",
            scope=OrganizationalPosition.Scope.UNIT,
            unit_type=OrganizationalUnit.UnitType.COMMISSION,
            allow_members=True,
            eligible_member_types=["lawyer"],
            allow_staff=False,
        )
        OrganizationalAppointment.objects.create(
            association=self.association,
            unit=commission,
            position=position,
            member_association_membership=member_bar,
        )

        commission_letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="APPT-INBOX-001",
            subject="نامه قابل مشاهده کمیسیون حمایت",
            sender_name="مرجع آزمایشی",
            created_by=self.user,
            registered_by=self.user,
            registered_at=timezone.now(),
        )
        commission_delivery = Delivery.objects.create(
            letter=commission_letter,
            recipient_unit=commission,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )
        route_form = RouteDeliveryForm(delivery=commission_delivery)
        route_target_ids = set(
            route_form.fields["recipient_unit"].queryset.values_list("pk", flat=True)
        )
        self.assertNotIn(commission_root.pk, route_target_ids)
        self.assertIn(finance.pk, route_target_ids)

        finance_letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="APPT-INBOX-002",
            subject="نامه خصوصی امور مالی",
            sender_name="مرجع آزمایشی",
            created_by=self.user,
            registered_by=self.user,
            registered_at=timezone.now(),
        )
        Delivery.objects.create(
            letter=finance_letter,
            recipient_unit=finance,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )

        confidential_letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            confidentiality=Letter.Confidentiality.CONFIDENTIAL,
            registration_number="APPT-INBOX-003",
            subject="نامه محرمانه کمیسیون",
            sender_name="مرجع محرمانه",
            created_by=self.user,
            registered_by=self.user,
            registered_at=timezone.now(),
        )
        Delivery.objects.create(
            letter=confidential_letter,
            recipient_unit=commission,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )

        self.client.force_login(member_user)
        inbox = self.client.get(reverse("secretariat:inbox"))

        self.assertEqual(inbox.status_code, 200)
        self.assertContains(inbox, "کارتابل مکاتبات")
        self.assertContains(inbox, commission_letter.subject)
        self.assertNotContains(inbox, finance_letter.subject)

        dashboard = self.client.get(reverse("secretariat:dashboard"))
        self.assertEqual(dashboard.status_code, 302)
        self.assertEqual(dashboard["Location"], reverse("secretariat:inbox"))
        self.assertNotContains(inbox, confidential_letter.subject)

        detail = self.client.get(
            reverse("secretariat:delivery_detail", kwargs={"pk": commission_delivery.pk})
        )
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.context["can_view_content"])
        self.assertFalse(detail.context["can_assign"])
        self.assertFalse(detail.context["can_route"])

        action = self.client.post(
            reverse(
                "secretariat:delivery_action",
                kwargs={"pk": commission_delivery.pk, "action": "received"},
            )
        )
        self.assertEqual(action.status_code, 302)
        commission_delivery.refresh_from_db()
        self.assertEqual(commission_delivery.status, Delivery.Status.RECEIVED)

        manager_only_route = self.client.post(
            reverse("secretariat:route_delivery", kwargs={"pk": commission_delivery.pk}),
            {"recipient_unit": finance.pk, "internal_note": "ارجاع غیرمجاز"},
        )
        self.assertEqual(manager_only_route.status_code, 403)
