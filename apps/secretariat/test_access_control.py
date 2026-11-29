
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

from .models import Delivery, DeliveryEvent, Letter, LetterAttachment
from .services import (
    assign_delivery_to_employee,
    register_letter,
    route_delivery_to_unit,
)


User = get_user_model()


class SecretariatAccessControlTests(TestCase):
    """HTTP-level access-control tests for secretariat deliveries."""

    def setUp(self):
        self.association = Association.objects.create(
            name="کانون آزمایشی امنیت",
            code="SECURITY-TEST",
        )

        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )

        self.court = OrganizationalUnit.objects.create(
            association=self.association,
            name="دادسرا",
            code="prosecutor",
        )

        self.finance = OrganizationalUnit.objects.create(
            association=self.association,
            name="امور مالی",
            code="finance",
        )

        self.employee_group, _ = Group.objects.get_or_create(
            name=EMPLOYEES_GROUP_NAME
        )

        self.secretary = self._create_staff(
            username="security_secretary",
            unit=self.secretariat,
            role=UnitAssignment.Role.UNIT_MANAGER,
        )

        self.court_manager = self._create_staff(
            username="security_court_manager",
            unit=self.court,
            role=UnitAssignment.Role.UNIT_MANAGER,
        )

        self.court_employee = self._create_staff(
            username="security_court_employee",
            unit=self.court,
        )

        self.second_court_employee = self._create_staff(
            username="security_court_employee_2",
            unit=self.court,
            is_primary=False,
        )

        self.finance_employee = self._create_staff(
            username="security_finance_employee",
            unit=self.finance,
        )

    def _create_staff(
        self,
        *,
        username,
        unit,
        role=UnitAssignment.Role.STAFF,
        is_primary=True,
    ):
        user = User.objects.create_user(
            username=username,
            password="test-password",
        )
        user.groups.add(self.employee_group)

        membership = StaffMembership.objects.create(
            user=user,
            association=unit.association,
            employee_number=f"TEST-{username}",
            status=StaffMembership.Status.ACTIVE,
        )

        UnitAssignment.objects.create(
            membership=membership,
            unit=unit,
            role=role,
            title="کارمند آزمایشی",
            is_primary=is_primary,
            is_active=True,
        )

        return user

    def _create_routed_delivery(
        self,
        *,
        confidentiality=Letter.Confidentiality.UNIT,
    ):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.DRAFT,
            confidentiality=confidentiality,
            subject="موضوع محرمانه آزمایشی 78421",
            body="متن خصوصی نامه آزمایشی 93652",
            sender_name="مرجع قضایی آزمایشی",
            created_by=self.secretary,
        )

        registered_letter, intake_delivery = register_letter(
            letter_id=letter.pk,
            actor=self.secretary,
            registration_number="SEC-TEST-1405-001",
            intake_unit_id=self.secretariat.pk,
        )

        court_delivery = route_delivery_to_unit(
            delivery_id=intake_delivery.pk,
            recipient_unit_id=self.court.pk,
            actor=self.secretary,
            internal_note="یادداشت داخلی محرمانه 51739",
        )

        return registered_letter, intake_delivery, court_delivery

    def _open_delivery(self, user, delivery):
        self.client.force_login(user)
        url = reverse(
            "secretariat:delivery_detail",
            kwargs={"pk": delivery.pk},
        )
        return self.client.get(url)

    def test_issuer_can_track_delivery_without_seeing_letter_content(self):
        letter, _parent, delivery = self._create_routed_delivery()

        response = self._open_delivery(self.secretary, delivery)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            f"پیگیری ارجاع شماره {delivery.pk}",
        )

        self.assertNotContains(response, letter.subject)
        self.assertNotContains(response, letter.body)
        self.assertNotContains(
            response,
            "یادداشت داخلی محرمانه 51739",
        )

    def test_issuer_cannot_mark_issued_delivery_as_received(self):
        _letter, _parent, delivery = self._create_routed_delivery()

        self.client.force_login(self.secretary)

        response = self.client.post(
            reverse(
                "secretariat:delivery_action",
                kwargs={
                    "pk": delivery.pk,
                    "action": "received",
                },
            )
        )

        delivery.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(delivery.status, Delivery.Status.PENDING)

        self.assertFalse(
            delivery.events.filter(
                event_type=DeliveryEvent.Type.RECEIVED,
                actor=self.secretary,
            ).exists()
        )

    def test_issuer_cannot_download_recipient_attachment(self):
        letter, _parent, delivery = self._create_routed_delivery()

        attachment = LetterAttachment.objects.create(
            letter=letter,
            file="letters/security/private-document.pdf",
            original_name="PRIVATE-ATTACHMENT-51739.pdf",
            uploaded_by=self.secretary,
        )

        self.client.force_login(self.secretary)

        response = self.client.post(
            reverse(
                "secretariat:attachment_download",
                kwargs={
                    "delivery_id": delivery.pk,
                    "attachment_id": attachment.pk,
                },
            )
        )

        self.assertEqual(response.status_code, 302)

        self.assertFalse(
            delivery.events.filter(
                event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
                actor=self.secretary,
            ).exists()
        )


    def test_employee_download_with_unknown_attachment_id_is_controlled_and_not_audited(self):
        _letter, _parent, delivery = self._create_routed_delivery()
        self.client.force_login(self.court_employee)

        response = self.client.post(
            reverse(
                "secretariat:attachment_download",
                kwargs={"delivery_id": delivery.pk, "attachment_id": 999999},
            )
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            delivery.events.filter(
                event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
                actor=self.court_employee,
            ).exists()
        )

    def test_employee_download_of_missing_physical_file_returns_404_without_audit(self):
        _letter, _parent, delivery = self._create_routed_delivery()
        with TemporaryDirectory() as media_root, TemporaryDirectory() as private_root, override_settings(MEDIA_ROOT=media_root, PRIVATE_MEDIA_ROOT=private_root):
            attachment = LetterAttachment.objects.create(
                letter=delivery.letter,
                file="letters/missing/not-present.pdf",
                original_name="not-present.pdf",
                uploaded_by=self.secretary,
            )
            self.client.force_login(self.court_employee)
            self.client.raise_request_exception = False

            response = self.client.post(
                reverse(
                    "secretariat:attachment_download",
                    kwargs={"delivery_id": delivery.pk, "attachment_id": attachment.pk},
                )
            )

            self.assertEqual(response.status_code, 404)
            self.assertFalse(
                delivery.events.filter(
                    event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
                    actor=self.court_employee,
                    metadata__attachment_id=attachment.pk,
                ).exists()
            )

    def test_employee_download_records_event_after_file_can_be_opened(self):
        _letter, _parent, delivery = self._create_routed_delivery()
        with TemporaryDirectory() as media_root, TemporaryDirectory() as private_root, override_settings(MEDIA_ROOT=media_root, PRIVATE_MEDIA_ROOT=private_root):
            attachment = LetterAttachment.objects.create(
                letter=delivery.letter,
                file=SimpleUploadedFile(
                    "notice.pdf",
                    b"%PDF-1.7\nsecretariat download test\n",
                    content_type="application/pdf",
                ),
                original_name="notice.pdf",
                uploaded_by=self.secretary,
            )
            self.client.force_login(self.court_employee)
            response = self.client.post(
                reverse(
                    "secretariat:attachment_download",
                    kwargs={"delivery_id": delivery.pk, "attachment_id": attachment.pk},
                )
            )

            self.assertEqual(response.status_code, 200)
            self.assertTrue(
                delivery.events.filter(
                    event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
                    actor=self.court_employee,
                    metadata__attachment_id=attachment.pk,
                ).exists()
            )
            response.close()

    def test_employee_of_another_unit_cannot_open_delivery(self):
        _letter, _parent, delivery = self._create_routed_delivery()

        response = self._open_delivery(
            self.finance_employee,
            delivery,
        )

        self.assertEqual(response.status_code, 404)

    def test_regular_member_of_destination_unit_can_open_normal_letter(self):
        letter, _parent, delivery = self._create_routed_delivery(
            confidentiality=Letter.Confidentiality.UNIT,
        )

        response = self._open_delivery(
            self.court_employee,
            delivery,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, letter.subject)
        self.assertContains(response, letter.body)

    def test_legacy_confidential_flag_does_not_hide_unit_delivery_from_staff(self):
        letter, _parent, delivery = self._create_routed_delivery(
            confidentiality=Letter.Confidentiality.CONFIDENTIAL,
        )

        manager_response = self._open_delivery(
            self.court_manager,
            delivery,
        )

        self.assertEqual(manager_response.status_code, 200)
        self.assertContains(manager_response, letter.subject)

        employee_response = self._open_delivery(
            self.court_employee,
            delivery,
        )

        self.assertEqual(employee_response.status_code, 200)

    def test_confidential_personal_delivery_is_visible_only_to_named_recipient(self):
        letter, _parent, unit_delivery = self._create_routed_delivery(
            confidentiality=Letter.Confidentiality.CONFIDENTIAL,
        )

        personal_delivery = assign_delivery_to_employee(
            delivery_id=unit_delivery.pk,
            recipient_user_id=self.court_employee.pk,
            actor=self.court_manager,
        )

        recipient_response = self._open_delivery(
            self.court_employee,
            personal_delivery,
        )

        self.assertEqual(recipient_response.status_code, 200)
        self.assertContains(recipient_response, letter.subject)
        self.assertContains(recipient_response, letter.body)

        other_employee_response = self._open_delivery(
            self.second_court_employee,
            personal_delivery,
        )

        self.assertEqual(other_employee_response.status_code, 404)
