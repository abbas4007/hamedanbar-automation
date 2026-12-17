from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .models import Delivery, Letter
from .services import create_draft_letter

User = get_user_model()


class LetterRegistryTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(name="کانون آزمون دفتر ثبت", code="REG-HAM")
        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association, name="دبیرخانه", code="secretariat"
        )
        self.employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.manager = self._create_staff("registry-manager", UnitAssignment.Role.UNIT_MANAGER)
        self.staff = self._create_staff("registry-staff", UnitAssignment.Role.STAFF)
        self.client.force_login(self.manager)

    def _create_staff(self, username, role):
        user = User.objects.create_user(username=username, password="test-password")
        user.groups.add(self.employee_group)
        membership = StaffMembership.objects.create(
            user=user,
            association=self.association,
            employee_number=username,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=self.secretariat,
            role=role,
            is_primary=True,
            is_active=True,
        )
        return user

    def _create_registered_letter(self, *, direction, subject, number, **kwargs):
        values = {
            "association": self.association,
            "direction": direction,
            "status": Letter.Status.REGISTERED,
            "registration_number": number,
            "subject": subject,
            "created_by": self.manager,
            "registered_by": self.manager,
            "registered_at": timezone.now(),
        }
        if direction == Letter.Direction.INCOMING:
            values["sender_name"] = "مرجع آزمایشی"
        else:
            values.update({
                "origin_unit": self.secretariat,
                "recipient_organization": "سازمان گیرنده آزمایشی",
                "recipient_department": "واحد مکاتبات",
            })
        values.update(kwargs)
        letter = Letter.objects.create(**values)
        Delivery.objects.create(
            letter=letter,
            recipient_unit=self.secretariat,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        return letter

    def test_incoming_and_outgoing_registers_are_separate(self):
        incoming = self._create_registered_letter(
            direction=Letter.Direction.INCOMING,
            subject="موضوع نامه وارده آزمون",
            number="REG-IN-001",
        )
        outgoing = self._create_registered_letter(
            direction=Letter.Direction.OUTGOING,
            subject="موضوع نامه صادره آزمون",
            number="REG-OUT-001",
        )

        incoming_response = self.client.get(reverse("secretariat:incoming_letters"))
        outgoing_response = self.client.get(reverse("secretariat:outgoing_letters"))

        self.assertEqual(incoming_response.status_code, 200)
        self.assertContains(incoming_response, incoming.subject)
        self.assertNotContains(incoming_response, outgoing.subject)
        self.assertEqual(outgoing_response.status_code, 200)
        self.assertContains(outgoing_response, outgoing.subject)
        self.assertNotContains(outgoing_response, incoming.subject)

    def test_registry_create_button_uses_direction_specific_intake_form(self):
        incoming_response = self.client.get(reverse("secretariat:incoming_letters"))
        self.assertEqual(incoming_response.status_code, 200)
        self.assertContains(
            incoming_response,
            f'<a class="btn btn-primary" href="{reverse("secretariat:letter_create")}">ثبت نامه وارده</a>',
            html=True,
        )
        self.assertNotContains(
            incoming_response,
            f'<a class="btn btn-primary" href="{reverse("secretariat:outgoing_letter_create")}">ثبت نامه صادره</a>',
            html=True,
        )

        outgoing_response = self.client.get(reverse("secretariat:outgoing_letters"))
        self.assertEqual(outgoing_response.status_code, 200)
        self.assertContains(
            outgoing_response,
            f'<a class="btn btn-primary" href="{reverse("secretariat:outgoing_letter_create")}">ثبت نامه صادره</a>',
            html=True,
        )
        self.assertNotContains(
            outgoing_response,
            f'<a class="btn btn-primary" href="{reverse("secretariat:letter_create")}">ثبت نامه صادره</a>',
            html=True,
        )

    def test_registered_letter_detail_is_read_only_and_does_not_open_delivery_actions(self):
        letter = self._create_registered_letter(
            direction=Letter.Direction.INCOMING,
            subject="نامه ثبت‌شده فقط برای مشاهده",
            number="REG-READONLY-001",
        )
        response = self.client.get(reverse("secretariat:letter_detail", args=[letter.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تاریخچه ارجاع و تحویل")
        self.assertNotContains(response, "عملیات مجاز")
        self.assertNotContains(response, reverse("secretariat:route_delivery", args=[letter.deliveries.get().pk]))
        self.assertNotContains(response, reverse("secretariat:assign_delivery", args=[letter.deliveries.get().pk]))

    def test_outgoing_registration_has_separate_form_and_printable_record(self):
        response = self.client.get(reverse("secretariat:outgoing_letter_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ثبت نامه صادره")
        self.assertNotContains(response, 'name="sender_name"')
        self.assertNotContains(response, 'name="sender_reference_number"')

        response = self.client.post(
            reverse("secretariat:outgoing_letter_create"),
            {
                "direction": Letter.Direction.OUTGOING,
                "issue_date": "1405/09/19",
                "priority": Letter.Priority.NORMAL,
                "origin_unit": self.secretariat.pk,
                "confidentiality": Letter.Confidentiality.UNIT,
                "subject": "معرفی‌نامه صادره برای اداره مالیات",
                "recipient_title": "مدیرکل محترم امور مالیاتی",
                "recipient_name": "مدیرکل",
                "recipient_organization": "اداره کل امور مالیاتی",
                "recipient_department": "واحد حقوقی",
                "recipient_address": "همدان",
                "beneficiary_name": "وکیل آزمایشی",
                "beneficiary_license_number": "HAM-12345",
                "signatory_name": "رئیس کانون",
                "signatory_title": "رئیس کانون وکلای دادگستری",
                "body": "متن رسمی نامه",
                "workflow_action": "register",
            },
        )
        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.get(subject="معرفی‌نامه صادره برای اداره مالیات")
        self.assertEqual(letter.direction, Letter.Direction.OUTGOING)
        self.assertEqual(letter.status, Letter.Status.REGISTERED)
        self.assertTrue(letter.registration_number)
        self.assertIsNotNone(letter.issue_date)
        self.assertEqual(letter.beneficiary_license_number, "HAM-12345")
        self.assertTrue(letter.deliveries.exists())

        detail = self.client.get(reverse("secretariat:letter_detail", args=[letter.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "مدیرکل محترم امور مالیاتی")
        self.assertContains(detail, "چاپ نامه / ذخیره PDF")
        print_response = self.client.get(reverse("secretariat:letter_print", args=[letter.pk]))
        self.assertEqual(print_response.status_code, 200)
        self.assertContains(print_response, "@page{size:A4")
        self.assertContains(print_response, letter.registration_number)
        self.assertContains(print_response, "رئیس کانون")

    def test_registry_filters_by_query(self):
        matched = self._create_registered_letter(
            direction=Letter.Direction.INCOMING,
            subject="نامه فیلتر ویژه 7712",
            number="REG-FILTER-01",
        )
        self._create_registered_letter(
            direction=Letter.Direction.INCOMING,
            subject="نامه دیگر",
            number="REG-FILTER-02",
        )
        response = self.client.get(reverse("secretariat:incoming_letters"), {"q": "7712"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, matched.subject)
        self.assertNotContains(response, "نامه دیگر")

    def test_registry_paginates_without_truncating_total(self):
        for index in range(26):
            self._create_registered_letter(
                direction=Letter.Direction.INCOMING,
                subject=f"نامه صفحه‌بندی {index}",
                number=f"REG-PAGE-{index:03d}",
            )
        first = self.client.get(reverse("secretariat:incoming_letters"))
        second = self.client.get(reverse("secretariat:incoming_letters"), {"page": 2})
        self.assertEqual(first.context["page_obj"].paginator.count, 26)
        self.assertEqual(first.context["page_obj"].paginator.per_page, 25)
        self.assertEqual(len(first.context["page_obj"]), 25)
        self.assertEqual(len(second.context["page_obj"]), 1)

    def test_draft_outgoing_letter_persists_recipient_details(self):
        letter = create_draft_letter(
            association_id=self.association.pk,
            actor=self.manager,
            subject="نامه صادره با گیرنده",
            direction=Letter.Direction.OUTGOING,
            origin_unit_id=self.secretariat.pk,
            recipient_name="مدیرکل امور حقوقی",
            recipient_organization="سازمان آزمایشی",
            recipient_department="اداره قراردادها",
        )
        self.assertEqual(letter.recipient_name, "مدیرکل امور حقوقی")
        self.assertEqual(letter.recipient_organization, "سازمان آزمایشی")
        self.assertEqual(letter.recipient_department, "اداره قراردادها")

    def test_unit_staff_can_read_but_cannot_mark_outgoing_dispatched(self):
        letter = self._create_registered_letter(
            direction=Letter.Direction.OUTGOING,
            subject="نامه برای کنترل مجوز ارسال",
            number="REG-DISPATCH-403",
        )
        self.client.force_login(self.staff)
        response = self.client.get(reverse("secretariat:letter_dispatch", args=[letter.pk]))
        self.assertEqual(response.status_code, 403)

    def test_unit_manager_can_mark_outgoing_letter_dispatched(self):
        letter = self._create_registered_letter(
            direction=Letter.Direction.OUTGOING,
            subject="نامه برای ثبت ارسال",
            number="REG-DISPATCH-200",
        )
        response = self.client.post(
            reverse("secretariat:letter_dispatch", args=[letter.pk]),
            {
                "recipient_name": "مدیر اداره",
                "recipient_organization": "سازمان گیرنده",
                "recipient_department": "واحد مکاتبات",
                "recipient_address": "همدان، خیابان آزمایشی",
                "dispatch_date": timezone.localdate().isoformat(),
                "dispatch_method": Letter.DispatchMethod.POSTAL,
                "dispatch_tracking_number": "POST-123456",
            },
        )
        self.assertEqual(response.status_code, 302)
        letter.refresh_from_db()
        self.assertEqual(letter.dispatch_method, Letter.DispatchMethod.POSTAL)
        self.assertEqual(letter.dispatch_tracking_number, "POST-123456")
        self.assertEqual(letter.dispatched_by_id, self.manager.pk)
        self.assertIsNotNone(letter.dispatch_date)

    def test_multiple_visible_deliveries_do_not_duplicate_registry_letter(self):
        letter = self._create_registered_letter(
            direction=Letter.Direction.INCOMING,
            subject="نامه با چند ارجاع",
            number="REG-DUP-001",
        )
        parent = letter.deliveries.get(parent_delivery__isnull=True)
        other_unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="واحد دوم",
            code="registry-second-unit",
        )
        Delivery.objects.create(
            letter=letter,
            parent_delivery=parent,
            recipient_unit=other_unit,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        response = self.client.get(reverse("secretariat:incoming_letters"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertEqual(len(response.context["page_obj"]), 1)

    def test_staff_only_sees_letters_within_existing_delivery_scope(self):
        letter = self._create_registered_letter(
            direction=Letter.Direction.INCOMING,
            subject="نامه خارج از محدوده کارمند",
            number="REG-SCOPE-001",
        )
        other_unit = OrganizationalUnit.objects.create(
            association=self.association,
            name="واحد بدون ارجاع",
            code="registry-unassigned-unit",
        )
        outsider = User.objects.create_user(username="registry-other-unit", password="test-password")
        outsider.groups.add(self.employee_group)
        membership = StaffMembership.objects.create(
            user=outsider,
            association=self.association,
            employee_number="registry-other-unit",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=other_unit,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(outsider)
        response = self.client.get(reverse("secretariat:incoming_letters"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 0)
        self.assertNotContains(response, letter.subject)

    def test_canceled_outgoing_letter_cannot_be_marked_dispatched(self):
        letter = self._create_registered_letter(
            direction=Letter.Direction.OUTGOING,
            subject="نامه لغوشده",
            number="REG-CANCELED-001",
        )
        letter.status = Letter.Status.CANCELED
        letter.save(update_fields=("status", "updated_at"))
        response = self.client.get(reverse("secretariat:outgoing_letters"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse("secretariat:letter_dispatch", args=[letter.pk]))
        dispatch_response = self.client.get(reverse("secretariat:letter_dispatch", args=[letter.pk]))
        self.assertEqual(dispatch_response.status_code, 404)

    def test_registry_requires_staff_membership(self):
        outsider = User.objects.create_user(username="registry-outsider", password="test-password")
        self.client.force_login(outsider)
        response = self.client.get(reverse("secretariat:incoming_letters"))
        self.assertEqual(response.status_code, 403)
