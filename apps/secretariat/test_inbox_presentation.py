from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from .models import Delivery, Letter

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
