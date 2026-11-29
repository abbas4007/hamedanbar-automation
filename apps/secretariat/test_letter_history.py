from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .models import Letter
from .services import create_draft_letter, register_letter

User = get_user_model()


@override_settings(ROOT_URLCONF="apps.secretariat.test_urls")
class LetterHistoryAndLatestNumberTests(TestCase):
    def setUp(self):
        self.association = Association.objects.create(
            name="کانون آزمون سابقه نامه", code="HIST-HAM"
        )
        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association, name="دبیرخانه", code="secretariat"
        )
        group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.user = User.objects.create_user(
            username="history-manager", password="test-password"
        )
        self.user.groups.add(group)
        membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=self.secretariat,
            title="کارشناس دبیرخانه",
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(self.user)

    def make_registered(self, direction, number, subject):
        draft = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject=subject,
            direction=direction,
            sender_name="مرجع آزمایشی" if direction == Letter.Direction.INCOMING else "",
            origin_unit_id=self.secretariat.pk if direction == Letter.Direction.OUTGOING else None,
            recipient_organization="سازمان آزمایشی" if direction == Letter.Direction.OUTGOING else "",
        )
        registered, _delivery = register_letter(
            letter_id=draft.pk,
            actor=self.user,
            registration_number=number,
            intake_unit_id=self.secretariat.pk,
        )
        return registered

    def test_latest_numbers_are_shown_only_on_registration_form(self):
        incoming = self.make_registered(
            Letter.Direction.INCOMING, "IN-1405-41", "آخرین وارده آزمون"
        )
        outgoing = self.make_registered(
            Letter.Direction.OUTGOING, "OUT-1405-19", "آخرین صادره آزمون"
        )

        for route_name in ("secretariat:incoming_letters", "secretariat:outgoing_letters"):
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "آخرین شماره ثبت‌شده در این دفتر")

        incoming_draft = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject="پیش‌نویس برای ثبت وارده",
            direction=Letter.Direction.INCOMING,
            sender_name="مرجع جدید",
        )
        incoming_form = self.client.get(
            reverse("secretariat:letter_register", args=[incoming_draft.pk])
        )
        self.assertEqual(incoming_form.status_code, 200)
        self.assertContains(incoming_form, incoming.registration_number)
        self.assertContains(incoming_form, "این نامه سابقه مکاتباتی دارد؟")
        self.assertContains(incoming_form, "پیروی نامه")
        self.assertNotContains(incoming_form, outgoing.registration_number)

        outgoing_draft = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject="پیش‌نویس برای ثبت صادره",
            direction=Letter.Direction.OUTGOING,
            origin_unit_id=self.secretariat.pk,
            recipient_organization="سازمان مقصد",
        )
        outgoing_form = self.client.get(
            reverse("secretariat:letter_register", args=[outgoing_draft.pk])
        )
        self.assertEqual(outgoing_form.status_code, 200)
        self.assertContains(outgoing_form, outgoing.registration_number)
        self.assertNotContains(outgoing_form, incoming.registration_number)

    def test_search_previous_letters_filters_direction_and_query(self):
        incoming = self.make_registered(
            Letter.Direction.INCOMING, "IN-HIST-001", "موضوع سابقه وارده"
        )
        self.make_registered(
            Letter.Direction.OUTGOING, "OUT-HIST-001", "موضوع سابقه صادره"
        )
        response = self.client.get(
            reverse("secretariat:letter_history_search"),
            {
                "association_id": self.association.pk,
                "direction": Letter.Direction.INCOMING,
                "q": "IN-HIST",
            },
        )
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertEqual([item["id"] for item in results], [incoming.pk])

    def test_registration_can_link_previous_letter_from_other_register(self):
        previous = self.make_registered(
            Letter.Direction.OUTGOING, "OUT-HIST-002", "نامه قبلی صادره"
        )
        draft = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject="نامه وارده دارای سابقه",
            direction=Letter.Direction.INCOMING,
            sender_name="مرجع جدید",
        )
        response = self.client.post(
            reverse("secretariat:letter_register", args=[draft.pk]),
            {
                "registration_number": "IN-HIST-NEW",
                "has_previous_correspondence": "on",
                "previous_letter_direction": Letter.Direction.OUTGOING,
                "previous_letter_id": str(previous.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(draft.previous_letter_id, previous.pk)

    def test_outgoing_registration_can_link_previous_incoming_letter(self):
        previous = self.make_registered(
            Letter.Direction.INCOMING, "IN-HIST-003", "نامه قبلی وارده"
        )
        draft = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject="نامه صادره دارای سابقه",
            direction=Letter.Direction.OUTGOING,
            origin_unit_id=self.secretariat.pk,
            recipient_organization="سازمان مقصد",
        )
        response = self.client.post(
            reverse("secretariat:letter_register", args=[draft.pk]),
            {
                "registration_number": "OUT-HIST-NEW",
                "has_previous_correspondence": "on",
                "previous_letter_direction": Letter.Direction.INCOMING,
                "previous_letter_id": str(previous.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(draft.previous_letter_id, previous.pk)

    def test_register_form_displays_latest_number_for_same_direction(self):
        latest = self.make_registered(
            Letter.Direction.INCOMING, "IN-1405-77", "آخرین نامه قبلی"
        )
        draft = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject="پیش‌نویس برای ثبت",
            direction=Letter.Direction.INCOMING,
            sender_name="مرجع جدید",
        )
        response = self.client.get(reverse("secretariat:letter_register", args=[draft.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, latest.registration_number)

    def test_history_search_requires_staff_authentication(self):
        self.client.logout()
        response = self.client.get(reverse("secretariat:letter_history_search"))
        self.assertEqual(response.status_code, 302)

    def test_letter_create_page_renders_both_numbers_and_history_search(self):
        incoming = self.make_registered(
            Letter.Direction.INCOMING, "IN-UI-1405-41", "آخرین نامه وارده رابط کاربری"
        )
        outgoing = self.make_registered(
            Letter.Direction.OUTGOING, "OUT-UI-1405-19", "آخرین نامه صادره رابط کاربری"
        )
        response = self.client.get(reverse("secretariat:letter_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, incoming.registration_number)
        self.assertContains(response, outgoing.registration_number)
        self.assertContains(response, "آخرین شماره نامه وارده")
        self.assertContains(response, "آخرین شماره نامه صادره")
        self.assertContains(response, "پیروی نامه")
        self.assertContains(response, "این نامه سابقه مکاتباتی دارد؟")
        self.assertContains(response, 'id="previous-letter-history-box"')

    def test_registry_numbers_are_auto_generated_per_register_and_year(self):
        first_incoming = self.make_registered(
            Letter.Direction.INCOMING, "", "آزمون شماره وارده اول"
        )
        second_incoming = self.make_registered(
            Letter.Direction.INCOMING, "", "آزمون شماره وارده دوم"
        )
        first_outgoing = self.make_registered(
            Letter.Direction.OUTGOING, "", "آزمون شماره صادره اول"
        )

        self.assertRegex(first_incoming.registration_number, r"^\d{4}-\d{5}$")
        self.assertRegex(second_incoming.registration_number, r"^\d{4}-\d{5}$")
        self.assertRegex(first_outgoing.registration_number, r"^\d{4}-\d{5}$")
        self.assertNotEqual(first_incoming.registration_number, "SHOULD-NOT-BE-USED-IN-001")
        self.assertNotEqual(second_incoming.registration_number, "SHOULD-NOT-BE-USED-IN-002")
        self.assertEqual(
            int(second_incoming.registration_number.rsplit("-", 1)[1]),
            int(first_incoming.registration_number.rsplit("-", 1)[1]) + 1,
        )
        # Incoming and outgoing have independent counters and may share the same visible number.
        self.assertEqual(first_outgoing.registration_number, first_incoming.registration_number)

    def test_previous_letter_search_returns_both_register_directions(self):
        incoming = self.make_registered(
            Letter.Direction.INCOMING, "SEARCH-IN-001", "موضوع مشترک برای جستجوی یکپارچه"
        )
        outgoing = self.make_registered(
            Letter.Direction.OUTGOING, "SEARCH-OUT-001", "موضوع مشترک برای جستجوی یکپارچه"
        )
        response = self.client.get(
            reverse("secretariat:letter_history_search"),
            {"association_id": self.association.pk, "q": "جستجوی یکپارچه"},
        )
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        found = {item["id"]: item["direction"] for item in results}
        self.assertEqual(found.get(incoming.pk), Letter.Direction.INCOMING)
        self.assertEqual(found.get(outgoing.pk), Letter.Direction.OUTGOING)
