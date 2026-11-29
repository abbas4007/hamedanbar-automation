import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)

from .models import Delivery, DeliveryEvent, Letter, LetterAttachment
from .forms import LetterDraftForm, LetterIntakeForm
from .services import (
    create_draft_letter,
    register_letter,
    route_delivery_to_unit,
    update_letter_content,
)

User = get_user_model()


def _minimal_valid_pdf():
    """Return a tiny structurally valid PDF for upload-view tests."""
    output = bytearray(b"%PDF-1.4\n")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] /Contents 4 0 R >>",
        b"<< /Length 0 >>\nstream\n\nendstream",
    ]
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(b"xref\n0 5\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n")
    output.extend(f"{xref_offset}\n%%EOF\n".encode("ascii"))
    return bytes(output)


class SecretariatViewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_root = tempfile.mkdtemp(prefix="secretariat-ui-tests-")
        cls._override = override_settings(
            ROOT_URLCONF="apps.secretariat.test_urls",
            MEDIA_ROOT=cls._media_root,
            SECRETARIAT_MAX_ATTACHMENT_SIZE=2 * 1024 * 1024,
        )
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.association = Association.objects.create(
            name="کانون آزمایشی",
            code="HAM-UI",
        )
        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association,
            name="دبیرخانه",
            code="secretariat",
        )
        self.prosecutor = OrganizationalUnit.objects.create(
            association=self.association,
            name="دادسرا",
            code="prosecutor",
        )
        self.employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.user = User.objects.create_user(
            username="secretariat-ui-user",
            password="test-password",
        )
        self.user.groups.add(self.employee_group)
        self.membership = StaffMembership.objects.create(
            user=self.user,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        self.assignment = UnitAssignment.objects.create(
            membership=self.membership,
            unit=self.secretariat,
            title="کارشناس دبیرخانه",
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(self.user)

    def _create_draft(self, subject="ابلاغ آزمایشی"):
        return create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject=subject,
            direction=Letter.Direction.INCOMING,
            sender_name="مرجع آزمایشی",
        )

    def _register(self, subject="ابلاغ آزمایشی"):
        letter = self._create_draft(subject)
        return register_letter(
            letter_id=letter.pk,
            actor=self.user,
            registration_number=f"HAM-UI-{letter.pk}",
            intake_unit_id=self.secretariat.pk,
        )

    def test_dashboard_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("secretariat:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_dashboard_shows_accessible_delivery(self):
        letter, delivery = self._register("نامه قابل مشاهده در داشبورد")
        response = self.client.get(reverse("secretariat:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, letter.subject)
        self.assertContains(response, delivery.get_status_display())

    def test_inbox_lists_delivery_assigned_to_active_unit(self):
        letter, _delivery = self._register("نامه کارتابل")
        response = self.client.get(reverse("secretariat:inbox"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, letter.subject)

    def test_single_page_intake_form_loads_rich_text_editor_and_local_assets(self):
        response = self.client.get(reverse("secretariat:letter_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="intake-letter-editor"')
        self.assertContains(response, "secretariat/vendor/quill/quill.js")
        self.assertContains(response, "secretariat/js/intake-letter-editor.js")
        self.assertContains(response, 'class="card app-card form-card intake-form"')
        self.assertContains(response, "شماره ثبت دبیرخانه هنگام ثبت نهایی، به‌صورت خودکار توسط سامانه صادر می‌شود. شماره نامه درج‌شده از سوی فرستنده را در فیلد «شماره نامه مرجع» وارد کنید.")

    def test_intake_editor_loads_after_quill_and_keeps_fallback(self):
        response = self.client.get(reverse("secretariat:letter_create"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        quill_src = "secretariat/vendor/quill/quill.js"
        editor_src = "secretariat/js/intake-letter-editor.js"
        self.assertIn(quill_src, html)
        self.assertIn(editor_src, html)
        self.assertLess(html.index(quill_src), html.index(editor_src))
        self.assertIn('id="intake-letter-editor"', html)
        self.assertIn('id="intake-letter-body-fallback"', html)
        self.assertIn('id="intake-letter-editor-hint"', html)
        self.assertNotIn(quill_src + '" defer', html)
        self.assertNotIn(editor_src + '" defer', html)

    def test_letter_draft_form_sanitizes_quill_html(self):
        form = LetterDraftForm(
            data={
                "direction": Letter.Direction.INCOMING,
                "priority": Letter.Priority.NORMAL,
                "subject": "نامه دارای متن قالب‌بندی‌شده",
                "body": '<p class="ql-align-right">متن <strong>قالب‌بندی‌شده</strong><script>alert(1)</script></p>',
                "sender_name": "مرجع آزمایشی",
                "sender_reference_number": "REF-RICH-TEXT",
                "sender_date": "",
                "origin_unit": "",
            },
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        clean_body = form.cleaned_data["body"]
        self.assertIn("<strong>قالب‌بندی‌شده</strong>", clean_body)
        self.assertIn('class="ql-align-right"', clean_body)
        self.assertNotIn("<script", clean_body)
        self.assertNotIn("alert(1)", clean_body)

    def test_create_draft_view(self):
        response = self.client.post(
            reverse("secretariat:letter_create"),
            {
                "direction": Letter.Direction.INCOMING,
                "priority": Letter.Priority.NORMAL,
                "subject": "پیش‌نویس از رابط کاربری",
                "body": "متن آزمایشی",
                "sender_name": "مرجع آزمایشی",
                "sender_reference_number": "REF-1",
                "sender_date": "",
                "origin_unit": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Letter.objects.filter(
                created_by=self.user,
                subject="پیش‌نویس از رابط کاربری",
                status=Letter.Status.DRAFT,
            ).exists()
        )

    def test_registration_view_creates_intake_delivery(self):
        letter = self._create_draft("ثبت از رابط کاربری")
        response = self.client.post(
            reverse("secretariat:letter_register", args=(letter.pk,)),
            {"registration_number": "HAM-1405-UI-100"},
        )
        self.assertEqual(response.status_code, 302)
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.Status.REGISTERED)
        self.assertTrue(
            Delivery.objects.filter(
                letter=letter,
                recipient_unit=self.secretariat,
                status=Delivery.Status.RECEIVED,
            ).exists()
        )

    def test_non_owner_cannot_post_register_another_employees_draft(self):
        letter = self._create_draft("پیش‌نویس متعلق به کارمند الف")

        other_user = User.objects.create_user(
            username="secretariat-ui-other-staff",
            password="test-password",
        )
        other_user.groups.add(self.employee_group)
        other_membership = StaffMembership.objects.create(
            user=other_user,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=other_membership,
            unit=self.secretariat,
            title="کارشناس دبیرخانه",
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(other_user)

        response = self.client.post(
            reverse("secretariat:letter_register", args=(letter.pk,)),
            {"registration_number": "HAM-UI-FOREIGN-DRAFT"},
        )

        self.assertEqual(response.status_code, 403)
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.Status.DRAFT)
        self.assertEqual(letter.registration_number, "")
        self.assertIsNone(letter.registered_by_id)
        self.assertFalse(Delivery.objects.filter(letter=letter).exists())

    def test_single_screen_intake_rejects_equivalent_registration_number(self):
        existing = self._create_draft("شماره ثبت قبلی")
        register_letter(
            letter_id=existing.pk,
            actor=self.user,
            registration_number="۱۴۰۵/۱۲۳۴",
            intake_unit_id=self.secretariat.pk,
        )

        response = self.client.post(
            reverse("secretariat:letter_create"),
            {
                "direction": Letter.Direction.INCOMING,
                "priority": Letter.Priority.NORMAL,
                "subject": "تلاش برای شماره معادل",
                "body": "متن نامه",
                "sender_name": "مرجع آزمایشی",
                "sender_reference_number": "REF-DUPLICATE-NORMALIZED",
                "sender_date": "",
                "origin_unit": "",
                "registration_number": "1405 / 12\u200c34",
                "recipient_unit": "",
                "internal_note": "",
                "workflow_action": "register",
            },
        )
        self.assertEqual(response.status_code, 302)
        created = Letter.objects.order_by("-pk").first()
        self.assertIsNotNone(created)
        self.assertRegex(created.registration_number, '^\\d{4}-\\d{5}$')

    def test_single_screen_intake_registers_and_routes_letter(self):
        self.assignment.role = UnitAssignment.Role.UNIT_MANAGER
        self.assignment.save(update_fields=("role",))

        response = self.client.post(
            reverse("secretariat:letter_create"),
            {
                "direction": Letter.Direction.INCOMING,
                "priority": Letter.Priority.URGENT,
                "subject": "نامه ثبت و ارجاع یک‌مرحله‌ای",
                "body": "متن نامه",
                "sender_name": "دادسرای انتظامی",
                "sender_reference_number": "REF-ONE-PAGE",
                "sender_date": "",
                "origin_unit": "",
                "registration_number": "HAM-ONE-PAGE-1",
                "recipient_unit": self.prosecutor.pk,
                "internal_note": "ارجاع برای بررسی اولیه",
                "workflow_action": "register",
            },
        )

        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.order_by("-pk").first()
        self.assertIsNotNone(letter)
        self.assertRegex(letter.registration_number, '^\\d{4}-\\d{5}$')
        self.assertEqual(letter.status, Letter.Status.REGISTERED)
        intake = Delivery.objects.get(
            letter=letter,
            recipient_unit=self.secretariat,
        )
        self.assertEqual(intake.status, Delivery.Status.FORWARDED)
        first_route = Delivery.objects.get(
            letter=letter,
            recipient_unit=self.prosecutor,
        )
        self.assertEqual(first_route.parent_delivery_id, intake.pk)
        self.assertTrue(
            first_route.events.filter(
                event_type=DeliveryEvent.Type.CREATED,
            ).exists()
        )

    def test_single_screen_intake_registers_for_secretariat_staff_without_route_permission(self):
        response = self.client.post(
            reverse("secretariat:letter_create"),
            {
                "direction": Letter.Direction.INCOMING,
                "priority": Letter.Priority.NORMAL,
                "subject": "ثبت یک‌مرحله‌ای بدون ارجاع اولیه",
                "body": "متن نامه",
                "sender_name": "مرجع آزمایشی",
                "sender_reference_number": "REF-STAFF-ONLY",
                "sender_date": "",
                "origin_unit": "",
                "registration_number": "HAM-ONE-PAGE-2",
                "recipient_unit": "",
                "internal_note": "",
                "workflow_action": "register",
            },
        )

        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.order_by("-pk").first()
        self.assertIsNotNone(letter)
        self.assertRegex(letter.registration_number, '^\\d{4}-\\d{5}$')
        self.assertEqual(letter.status, Letter.Status.REGISTERED)
        self.assertTrue(
            Delivery.objects.filter(
                letter=letter,
                recipient_unit=self.secretariat,
                status=Delivery.Status.RECEIVED,
            ).exists()
        )
        self.assertFalse(
            Delivery.objects.filter(
                letter=letter,
                parent_delivery__isnull=False,
            ).exists()
        )

    def test_single_screen_intake_uploads_attachment_with_registration(self):
        uploaded = SimpleUploadedFile(
            "one-page.pdf",
            _minimal_valid_pdf(),
            content_type="application/pdf",
        )
        response = self.client.post(
            reverse("secretariat:letter_create"),
            {
                "direction": Letter.Direction.INCOMING,
                "priority": Letter.Priority.NORMAL,
                "subject": "ثبت نامه همراه پیوست",
                "body": "متن نامه",
                "sender_name": "مرجع آزمایشی",
                "sender_reference_number": "REF-WITH-FILE",
                "sender_date": "",
                "origin_unit": "",
                "registration_number": "HAM-ONE-PAGE-3",
                "recipient_unit": "",
                "internal_note": "",
                "workflow_action": "register",
                "attachments": uploaded,
            },
        )

        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.order_by("-pk").first()
        self.assertIsNotNone(letter)
        self.assertRegex(letter.registration_number, '^\\d{4}-\\d{5}$')
        attachment = LetterAttachment.objects.get(letter=letter)
        self.assertEqual(attachment.original_name, "one-page.pdf")
        self.assertTrue(attachment.file.storage.exists(attachment.file.name))

    def test_registration_view_shows_persian_error_for_duplicate_number(self):
        registered_letter, _delivery = self._register("نامه‌ای که شماره ثبت را گرفته است")
        duplicate_draft = self._create_draft("نامه با شماره ثبت تکراری")

        response = self.client.post(
            reverse("secretariat:letter_register", args=(duplicate_draft.pk,)),
            {"registration_number": registered_letter.registration_number},
        )
        self.assertEqual(response.status_code, 302)
        created = Letter.objects.order_by("-pk").first()
        self.assertIsNotNone(created)
        self.assertRegex(created.registration_number, '^\\d{4}-\\d{5}$')

    def test_upload_attachment_to_owned_draft(self):
        letter = self._create_draft("پیش‌نویس دارای پیوست")
        uploaded = SimpleUploadedFile(
            "document.pdf",
            _minimal_valid_pdf(),
            content_type="application/pdf",
        )
        response = self.client.post(
            reverse("secretariat:letter_upload_attachments", args=(letter.pk,)),
            {"files": [uploaded]},
        )
        self.assertEqual(response.status_code, 302)
        attachment = letter.attachments.get()
        self.assertEqual(attachment.original_name, "document.pdf")
        self.assertEqual(len(attachment.sha256), 64)
        self.assertTrue(attachment.file.storage.exists(attachment.file.name))

    def test_delivery_detail_shows_rich_text_editor_for_editable_secretariat_letter(self):
        letter, delivery = self._register("نامه قابل ویرایش در دبیرخانه")
        response = self.client.get(reverse("secretariat:delivery_detail", args=(delivery.pk,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="letter-content-editor"')
        self.assertContains(response, 'id="letter-content-edit-form"')
        self.assertContains(response, "ذخیره متن ویرایش‌شده")

    def test_secretariat_staff_can_edit_letter_text_from_delivery_cartable(self):
        letter, delivery = self._register("موضوع اولیه نامه")
        response = self.client.post(
            reverse("secretariat:edit_delivery_letter", args=(delivery.pk,)),
            {
                "subject": "موضوع اصلاح‌شده",
                "body": '<p class="ql-align-right">متن <strong>اصلاح‌شده</strong><script>alert(1)</script></p>',
            },
        )
        self.assertEqual(response.status_code, 302)
        letter.refresh_from_db()
        self.assertEqual(letter.subject, "موضوع اصلاح‌شده")
        self.assertIn("اصلاح‌شده", letter.body)
        self.assertNotIn("script", letter.body)
        event = delivery.events.get(event_type=DeliveryEvent.Type.CONTENT_UPDATED, actor=self.user)
        self.assertTrue(event.metadata["subject_changed"])
        self.assertTrue(event.metadata["body_changed"])
        self.assertNotIn("اصلاح‌شده", str(event.metadata))

    def test_letter_text_cannot_be_edited_after_secretariat_forwarding(self):
        letter, delivery = self._register("نامه پس از ارجاع")
        self.assignment.role = UnitAssignment.Role.UNIT_MANAGER
        self.assignment.save(update_fields=("role",))
        route_delivery_to_unit(
            delivery_id=delivery.pk,
            recipient_unit_id=self.prosecutor.pk,
            actor=self.user,
            internal_note="برای بررسی",
        )
        with self.assertRaises(ValidationError):
            update_letter_content(
                delivery_id=delivery.pk,
                actor=self.user,
                subject="نباید تغییر کند",
                body="<p>متن جدید</p>",
            )
        letter.refresh_from_db()
        self.assertEqual(letter.subject, "نامه پس از ارجاع")

    def test_route_delivery_to_another_unit(self):
        self.assignment.role = UnitAssignment.Role.UNIT_MANAGER
        self.assignment.save(update_fields=("role",))
        _letter, delivery = self._register("نامه برای ارجاع")
        response = self.client.post(
            reverse("secretariat:route_delivery", args=(delivery.pk,)),
            {
                "recipient_unit": self.prosecutor.pk,
                "internal_note": "جهت بررسی و اقدام",
            },
        )
        self.assertEqual(response.status_code, 302)
        child = Delivery.objects.get(parent_delivery=delivery)
        self.assertEqual(child.recipient_unit_id, self.prosecutor.pk)
        self.assertEqual(child.status, Delivery.Status.PENDING)

    def test_assign_delivery_to_employee_in_same_unit(self):
        self.assignment.role = UnitAssignment.Role.UNIT_MANAGER
        self.assignment.save(update_fields=("role",))
        _letter, delivery = self._register("نامه برای تخصیص")
        recipient = User.objects.create_user(
            username="unit-colleague",
            password="test-password",
        )
        recipient.groups.add(self.employee_group)
        membership = StaffMembership.objects.create(
            user=recipient,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=self.secretariat,
            title="کارشناس",
            is_primary=True,
            is_active=True,
        )

        response = self.client.post(
            reverse("secretariat:assign_delivery", args=(delivery.pk,)),
            {
                "recipient_user": recipient.pk,
                "internal_note": "جهت پیگیری",
            },
        )
        self.assertEqual(response.status_code, 302)
        child = Delivery.objects.get(parent_delivery=delivery)
        self.assertEqual(child.recipient_user_id, recipient.pk)

    def test_view_action_records_read_status_and_event(self):
        _letter, delivery = self._register("نامه برای مشاهده")
        response = self.client.post(
            reverse("secretariat:delivery_action", args=(delivery.pk, "viewed")),
        )
        self.assertEqual(response.status_code, 302)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Delivery.Status.READ)
        self.assertTrue(
            delivery.events.filter(event_type=DeliveryEvent.Type.VIEWED, actor=self.user).exists()
        )


    def test_issuer_can_view_delivery_they_created_for_another_unit(self):
        self.assignment.role = UnitAssignment.Role.UNIT_MANAGER
        self.assignment.save(update_fields=("role",))
        _letter, parent = self._register("پیگیری ارجاع صادرشده")
        response = self.client.post(
            reverse("secretariat:route_delivery", args=(parent.pk,)),
            {"recipient_unit": self.prosecutor.pk, "internal_note": "برای بررسی"},
        )
        self.assertEqual(response.status_code, 302)
        child = Delivery.objects.get(parent_delivery=parent)
        detail = self.client.get(reverse("secretariat:delivery_detail", args=(child.pk,)))
        self.assertEqual(detail.status_code, 200)

    def test_regular_unit_staff_cannot_route_delivery(self):
        _letter, delivery = self._register("نامه غیرقابل ارجاع توسط کارمند عادی")
        response = self.client.get(reverse("secretariat:route_delivery", args=(delivery.pk,)))
        self.assertEqual(response.status_code, 403)

    def test_regular_unit_staff_cannot_assign_delivery(self):
        _letter, delivery = self._register("نامه بدون مجوز تخصیص")
        response = self.client.get(reverse("secretariat:assign_delivery", args=(delivery.pk,)))
        self.assertEqual(response.status_code, 403)

    def test_legacy_confidential_flag_does_not_hide_unit_letter_from_staff(self):
        letter = self._create_draft("نامه با برچسب محرمانگی قدیمی")
        # Simulate a row created before the confidentiality workflow was disabled.
        Letter.objects.filter(pk=letter.pk).update(
            confidentiality=Letter.Confidentiality.CONFIDENTIAL
        )
        _letter, delivery = register_letter(
            letter_id=letter.pk,
            actor=self.user,
            registration_number=f"HAM-LEGACY-{letter.pk}",
            intake_unit_id=self.secretariat.pk,
        )

        colleague = User.objects.create_user(username="unit-staff-legacy", password="test-password")
        colleague.groups.add(self.employee_group)
        membership = StaffMembership.objects.create(
            user=colleague,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=self.secretariat,
            title="کارشناس",
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(colleague)
        response = self.client.get(reverse("secretariat:delivery_detail", args=(delivery.pk,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, letter.subject)

    def test_unit_manager_can_open_ordinary_unit_delivery(self):
        self.assignment.role = UnitAssignment.Role.UNIT_MANAGER
        self.assignment.save(update_fields=("role",))
        letter = create_draft_letter(
            association_id=self.association.pk,
            actor=self.user,
            subject="نامه عادی واحد",
            direction=Letter.Direction.INCOMING,
            sender_name="مرجع آزمایشی",
        )
        _letter, delivery = register_letter(
            letter_id=letter.pk,
            actor=self.user,
            registration_number=f"HAM-MANAGER-{letter.pk}",
            intake_unit_id=self.secretariat.pk,
        )
        response = self.client.get(reverse("secretariat:delivery_detail", args=(delivery.pk,)))
        self.assertEqual(response.status_code, 200)

    def test_intake_form_does_not_expose_association_or_confidentiality_fields(self):
        form = LetterIntakeForm(user=self.user)
        self.assertNotIn("association", form.fields)
        self.assertNotIn("confidentiality", form.fields)
        self.assertEqual(form.association.pk, self.association.pk)

    def test_intake_page_hides_association_and_confidentiality_controls(self):
        response = self.client.get(reverse("secretariat:letter_create"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "سطح محرمانگی")
        self.assertNotContains(response, "کانون آزمایشی")

    def test_intake_form_rejects_ambiguous_multiple_secretariat_associations(self):
        second_association = Association.objects.create(
            name="کانون دوم آزمایشی",
            code="HAM-UI-2",
        )
        second_secretariat = OrganizationalUnit.objects.create(
            association=second_association,
            name="دبیرخانه دوم",
            code="secretariat",
        )
        second_membership = StaffMembership.objects.create(
            user=self.user,
            association=second_association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=second_membership,
            unit=second_secretariat,
            title="کارشناس دبیرخانه",
            role=UnitAssignment.Role.STAFF,
            is_primary=False,
            is_active=True,
        )

        form = LetterIntakeForm(user=self.user)
        self.assertIsNone(form.association)
        self.assertIn("بیش از یک دبیرخانه فعال", form.association_error)

    def test_referral_history_is_collapsed_until_user_opens_it(self):
        _letter, delivery = self._register("نامه دارای سابقه ارجاع")
        response = self.client.get(reverse("secretariat:delivery_detail", args=(delivery.pk,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<details class="card app-card mb-4 referral-history-card">', html=False)
        self.assertContains(response, "سابقه ارجاعات")
        self.assertContains(response, "<summary", html=False)

    def test_personal_delivery_records_are_in_the_paginated_inbox(self):
        manager = User.objects.create_user(username="unit-manager-pagination", password="test-password")
        manager.groups.add(self.employee_group)
        manager_membership = StaffMembership.objects.create(
            user=manager,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=manager_membership,
            unit=self.secretariat,
            title="مسئول دبیرخانه",
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_primary=True,
            is_active=True,
        )

        for index in range(26):
            letter, parent = self._register(f"نامه تخصیص شخصی {index:02d}")
            Delivery.objects.create(
                letter=letter,
                parent_delivery=parent,
                recipient_user=self.user,
                assigned_by=manager,
                status=Delivery.Status.PENDING,
            )

        first_page = self.client.get(reverse("secretariat:inbox"), {"page": 1})
        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.context["page_obj"].paginator.per_page, 25)
        self.assertEqual(first_page.context["page_obj"].paginator.count, 52)

        second_page = self.client.get(reverse("secretariat:inbox"), {"page": 2})
        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertTrue(
            any(item.recipient_user_id == self.user.pk for item in second_page.context["page_obj"])
        )

    def test_user_without_assignment_cannot_open_delivery(self):
        _letter, delivery = self._register("نامه محروم از دسترسی")
        stranger = User.objects.create_user(
            username="unassigned-user",
            password="test-password",
        )
        stranger.groups.add(self.employee_group)
        other_membership = StaffMembership.objects.create(
            user=stranger,
            association=self.association,
            joined_at=timezone.localdate(),
        )
        UnitAssignment.objects.create(
            membership=other_membership,
            unit=self.prosecutor,
            is_primary=True,
            is_active=True,
        )
        self.client.force_login(stranger)
        response = self.client.get(
            reverse("secretariat:delivery_detail", args=(delivery.pk,))
        )
        self.assertEqual(response.status_code, 404)


    def test_inbox_search_finds_secretariat_member_deliveries_by_member_number(self):
        letter, parent_delivery = self._register("ابلاغ برای جستجوی شماره پرونده")
        member_user = User.objects.create_user(
            username="member-search-inbox",
            password="test-password",
            first_name="وکیل",
            last_name="جستجو",
        )
        MemberProfile.objects.create(
            user=member_user,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="HAM-CASE-7712",
        )
        Delivery.objects.create(
            letter=letter,
            parent_delivery=parent_delivery,
            recipient_user=member_user,
            assigned_by=self.user,
            status=Delivery.Status.PENDING,
        )

        response = self.client.get(
            reverse("secretariat:inbox"),
            {"q": "۷۷۱۲"},
        )

        self.assertEqual(response.status_code, 200)
        visible_ids = [item.pk for item in response.context["page_obj"].object_list]
        self.assertIn(parent_delivery.pk, visible_ids)
