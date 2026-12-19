from __future__ import annotations
from .services import update_letter_content
from tempfile import TemporaryDirectory
from io import BytesIO
from PIL import Image, ImageDraw
from .sms_outbox_models import OnlineRequestTrackingSMSOutbox
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from unittest.mock import patch
from datetime import timedelta
from django.utils import timezone

from apps.secretariat.online_request_sms_services import (
    enqueue_online_request_tracking_sms,
)

from apps.secretariat.tasks import (
    dispatch_pending_online_request_tracking_sms,
)
from apps.accounts.sms_backends import GhasedakRejectedError
from apps.secretariat.tasks import send_online_request_tracking_sms
from apps.members.models import MemberProfile
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .online_request_models import OnlineRequest, OnlineRequestAttachment,OnlineRequestReceptionSetting
from .online_request_services import (
    register_online_request,
    reject_online_request,
    start_online_request_review,
    submit_online_request,
)
from .rich_text import rich_html_has_text, sanitize_rich_html


def _signature_upload(name="امضای وکیل.png"):
    """Build a real PNG signature fixture accepted by the upload validator."""
    buffer = BytesIO()
    image = Image.new("RGBA", (600, 220), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.line(
        [(30, 170), (120, 80), (210, 145), (310, 55), (430, 135), (560, 45)],
        fill=(24, 40, 63, 255),
        width=9,
    )
    image.save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def _minimal_valid_pdf():
    """Return a tiny standards-shaped PDF with a real xref and trailer.

    Keep the upload-security validator strict; test a valid document rather
    than weakening PDF validation to accept a header-only byte string.
    """
    chunks = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    offsets = [0]
    objects = [
        b"1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n",
        b"2 0 obj\n<</Type/Pages/Kids[3 0 R]/Count 1>>\nendobj\n",
        b"3 0 obj\n<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<<>>/Contents 4 0 R>>\nendobj\n",
        b"4 0 obj\n<</Length 0>>\nstream\n\nendstream\nendobj\n",
    ]
    for obj in objects:
        offsets.append(sum(map(len, chunks)))
        chunks.append(obj)
    xref_offset = sum(map(len, chunks))
    xref = [b"xref\n0 5\n", b"0000000000 65535 f \n"]
    xref.extend(f"{offset:010d} 00000 n \n".encode("ascii") for offset in offsets[1:])
    chunks.extend(xref)
    chunks.append(
        b"trailer\n<</Size 5/Root 1 0 R>>\nstartxref\n"
        + str(xref_offset).encode("ascii")
        + b"\n%%EOF\n"
    )
    return b"".join(chunks)


class OnlineRequestRichTextTests(TestCase):
    def test_sanitizer_keeps_quill_formatting_and_removes_executable_markup(self):
        source = (
            '<p class="ql-align-right" onclick="alert(1)">سلام '
            '<strong>دادگستری</strong><script>alert(2)</script>'
            '<a href="javascript:alert(3)">پیوند</a></p>'
        )
        cleaned = sanitize_rich_html(source)
        self.assertIn('class="ql-align-right"', cleaned)
        self.assertIn("<strong>دادگستری</strong>", cleaned)
        self.assertNotIn("onclick", cleaned)
        self.assertNotIn("script", cleaned)
        self.assertNotIn("javascript:", cleaned)

    def test_empty_quill_document_is_not_a_valid_request_body(self):
        self.assertFalse(rich_html_has_text("<p><br></p>"))
        self.assertTrue(rich_html_has_text("<p>متن درخواست</p>"))


class OnlineRequestWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.member_group, _ = Group.objects.get_or_create(name="Members")
        cls.employee_group, _ = Group.objects.get_or_create(name="Employees")

        cls.association = Association.objects.create(name="کانون آزمایشی", code="test-bar")
        cls.secretariat_unit = OrganizationalUnit.objects.create(
            association=cls.association,
            name="دبیرخانه",
            code="secretariat",
        )

        cls.member_user = User.objects.create_user(
            username="online-member-test",
            password="not-used-for-otp",
            mobile="09121112233",
        )
        cls.member_user.groups.add(cls.member_group)
        cls.member_profile = MemberProfile.objects.create(
            user = cls.member_user,
            member_type = MemberProfile.MemberType.LAWYER,
            membership_status = MemberProfile.MembershipStatus.ACTIVE,
        )

        cls.other_member_user = User.objects.create_user(
            username="online-member-other",
            password="not-used-for-otp",
            mobile="09123334455",
        )
        cls.other_member_user.groups.add(cls.member_group)
        cls.other_member_profile = MemberProfile.objects.create(
            user = cls.other_member_user,
            member_type = MemberProfile.MemberType.LAWYER,
            membership_status = MemberProfile.MembershipStatus.ACTIVE,
        )

        cls.staff_user = User.objects.create_user(
            username="online-secretariat-staff",
            password="staff-test-password",
            mobile="09125556677",
        )
        cls.staff_user.groups.add(cls.employee_group)
        cls.membership = StaffMembership.objects.create(
            user=cls.staff_user,
            association=cls.association,
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=cls.membership,
            unit=cls.secretariat_unit,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        # Configure the fixed online-request receptionist for this association.
        cls.reception_setting = OnlineRequestReceptionSetting.objects.create(
            association=cls.association,
            receptionist=cls.staff_user,
        )

    def test_online_request_letter_cannot_be_edited_by_secretariat(self) :
        online_request = self.create_request()

        start_online_request_review(
            request_id = online_request.pk,
            actor = self.staff_user,
        )

        _, letter = register_online_request(
            request_id = online_request.pk,
            actor = self.staff_user,
        )

        delivery = letter.deliveries.get(
            recipient_unit = self.secretariat_unit
        )

        original_subject = letter.subject
        original_body = letter.body

        with self.assertRaises(ValidationError) :
            update_letter_content(
                delivery_id = delivery.pk,
                actor = self.staff_user,
                subject = "موضوع دستکاری‌شده",
                body = "<p>متن دستکاری‌شده</p>",
            )

        letter.refresh_from_db()

        self.assertEqual(letter.subject, original_subject)
        self.assertEqual(letter.body, original_body)
        
    def test_registering_request_does_not_create_another_tracking_sms(self) :
        online_request = self.create_request()

        outbox_before = OnlineRequestTrackingSMSOutbox.objects.get(
            online_request = online_request,
        )

        start_online_request_review(
            request_id = online_request.pk,
            actor = self.staff_user,
        )

        register_online_request(
            request_id = online_request.pk,
            actor = self.staff_user,
        )

        outbox_after = OnlineRequestTrackingSMSOutbox.objects.get(
            online_request = online_request,
        )

        self.assertEqual(outbox_before.pk, outbox_after.pk)
        self.assertEqual(
            OnlineRequestTrackingSMSOutbox.objects.filter(
                online_request = online_request,
            ).count(),
            1,
        )
        self.assertEqual(
            outbox_after.tracking_code,
            online_request.reference_code,
        )

    def create_request(self, *, files=None):
        return submit_online_request(
            member_profile=self.member_profile,
            actor=self.member_user,
            subject="درخواست آزمایشی",
            body_html="<p class='ql-align-right'>متن <strong>آزمایشی</strong></p>",
            files=files or [],
        )

    def test_member_print_embeds_the_registered_signature(self):
        online_request = self.create_request(files=[_signature_upload()])
        self.client.force_login(self.member_user)

        response = self.client.get(
            reverse("accounts:lawyer_online_request_print", args=[online_request.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data:image/png;base64,")
        self.assertContains(response, "امضای ثبت‌شده متقاضی")

    def test_member_print_supports_legacy_signature_attachment_names(self):
        online_request = self.create_request(
            files=[_signature_upload("__lawyer_signature__legacy.png")]
        )
        self.client.force_login(self.member_user)

        response = self.client.get(
            reverse("accounts:lawyer_online_request_print", args=[online_request.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data:image/png;base64,")

    def test_member_can_download_a_signed_pdf(self):
        online_request = self.create_request(files=[_signature_upload()])
        self.client.force_login(self.member_user)

        response = self.client.get(
            reverse("accounts:lawyer_online_request_pdf", args=[online_request.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("attachment;", response["Content-Disposition"])
        pdf_content = b"".join(response.streaming_content)
        self.assertTrue(pdf_content.startswith(b"%PDF-"))
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")

    def test_secretariat_can_download_a_signed_pdf(self):
        online_request = self.create_request(files=[_signature_upload()])
        self.client.force_login(self.staff_user)

        response = self.client.get(
            reverse("secretariat:online_request_pdf", args=[online_request.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("attachment;", response["Content-Disposition"])
        pdf_content = b"".join(response.streaming_content)
        self.assertTrue(pdf_content.startswith(b"%PDF-"))
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")

    def test_member_request_print_uses_shared_branded_template_and_direct_print(self):
        online_request = self.create_request()
        self.client.force_login(self.member_user)

        response = self.client.get(
            reverse("accounts:lawyer_online_request_print", args=[online_request.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "online_requests/print.html")
        self.assertContains(response, "members/images/hamadan-bar-logo.png")
        self.assertContains(response, 'onclick="window.print()"')
        self.assertContains(
            response,
            reverse("accounts:lawyer_online_request_detail", args=[online_request.pk]),
        )
        self.assertNotContains(response, "printLetterAfterFontsReady")
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_secretariat_request_print_uses_same_branded_template(self):
        online_request = self.create_request()
        self.client.force_login(self.staff_user)

        response = self.client.get(
            reverse("secretariat:online_request_print", args=[online_request.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "online_requests/print.html")
        self.assertContains(response, "members/images/hamadan-bar-logo.png")
        self.assertContains(response, 'onclick="window.print()"')
        self.assertContains(
            response,
            reverse("secretariat:online_request_detail", args=[online_request.pk]),
        )
        self.assertNotContains(response, "printLetterAfterFontsReady")
        self.assertEqual(response["Cache-Control"], "private, no-store")


    def test_member_can_submit_request_and_get_reference_code(self):
        online_request = self.create_request()
        self.assertRegex(online_request.reference_code, r"^HMB-\d{4}-\d{6,}$")
        self.assertEqual(online_request.status, OnlineRequest.Status.SUBMITTED)
        self.assertTrue(online_request.events.filter(event_type="submitted").exists())
        self.assertEqual(online_request.member_profile_id, self.member_profile.pk)
        outbox = OnlineRequestTrackingSMSOutbox.objects.get(
            online_request=online_request,
        )

        self.assertEqual(outbox.tracking_code, online_request.reference_code)
        self.assertEqual(outbox.destination_mobile, "09121112233")
        self.assertEqual(
            outbox.status,
            OnlineRequestTrackingSMSOutbox.Status.PENDING,
        )
        self.assertEqual(outbox.attempt_count, 0)

    def test_tracking_code_is_immutable_after_creation(self):
        online_request = self.create_request()
        original_code = online_request.reference_code
        online_request.subject = "موضوع ویرایش‌شده"
        online_request.save(update_fields=("subject", "updated_at"))
        online_request.refresh_from_db()
        self.assertEqual(online_request.reference_code, original_code)

        online_request.reference_code = "HMB-1405-999999"
        with self.assertRaises(ValidationError):
            online_request.save(update_fields=("reference_code",))

    def test_requester_cannot_submit_for_another_member(self):
        with self.assertRaises(PermissionDenied):
            submit_online_request(
                member_profile=self.other_member_profile,
                actor=self.member_user,
                subject="درخواست غیرمجاز",
                body_html="<p>متن</p>",
                files=[],
            )

    def test_online_request_registration_numbers_are_generated_and_unique(self) :
        first_request = self.create_request()
        start_online_request_review(
            request_id = first_request.pk,
            actor = self.staff_user,
        )
        _, first_letter = register_online_request(
            request_id = first_request.pk,
            actor = self.staff_user,
        )

        second_request = self.create_request()
        start_online_request_review(
            request_id = second_request.pk,
            actor = self.staff_user,
        )
        _, second_letter = register_online_request(
            request_id = second_request.pk,
            actor = self.staff_user,
        )

        self.assertTrue(first_letter.registration_number)
        self.assertTrue(second_letter.registration_number)

        self.assertNotEqual(
            first_letter.registration_number_normalized,
            second_letter.registration_number_normalized,
        )

    def test_office_staff_can_review_and_convert_request_to_incoming_letter(self):
        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        registered, letter = register_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
        )
        self.assertTrue(letter.registration_number)
        self.assertTrue(letter.registration_number_normalized)
        self.assertEqual(registered.status, OnlineRequest.Status.REGISTERED)
        self.assertEqual(registered.registered_letter_id, letter.pk)
        self.assertEqual(letter.direction, "incoming")
        self.assertEqual(letter.status, "registered")
        self.assertEqual(letter.sender_reference_number, online_request.reference_code)
        self.assertTrue(letter.deliveries.filter(recipient_unit=self.secretariat_unit).exists())
        self.client.force_login(self.staff_user)
        detail_response = self.client.get(
            reverse("secretariat:letter_detail", args=[letter.pk])
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "تاریخچه ارجاع و تحویل")
        self.assertNotContains(detail_response, "عملیات مجاز")

    def test_request_cannot_be_registered_twice(self):
        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        register_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
        )
        with self.assertRaises(ValidationError):
            register_online_request(
                request_id=online_request.pk,
                actor=self.staff_user,
            )

    def test_staff_without_secretariat_assignment_cannot_review(self):
        other_staff = get_user_model().objects.create_user(
            username="other-staff-no-unit",
            password="staff-test-password",
        )
        other_staff.groups.add(self.employee_group)
        online_request = self.create_request()
        with self.assertRaises(PermissionDenied):
            start_online_request_review(request_id=online_request.pk, actor=other_staff)

    def test_rejection_sms_outbox_is_created_and_dispatched_after_commit(self):
        from unittest.mock import patch
        from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox

        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        with patch("apps.secretariat.online_request_rejection_sms_services.enqueue_online_request_rejection_sms") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                rejected = reject_online_request(
                    request_id=online_request.pk,
                    actor=self.staff_user,
                    reason="مدرک لازم پیوست نشده است.",
                )
        outbox = OnlineRequestRejectionSMSOutbox.objects.get(online_request=rejected)
        self.assertEqual(rejected.status, OnlineRequest.Status.REJECTED)
        self.assertEqual(outbox.status, OnlineRequestRejectionSMSOutbox.Status.PENDING)
        self.assertEqual(outbox.reason_excerpt, "مدرک لازم پیوست نشده است.")
        self.assertEqual(outbox.destination_mobile, "09121112233")
        enqueue.assert_called_once_with(outbox.pk)

    def test_rejection_sms_task_marks_sent_and_does_not_send_twice(self):
        from unittest.mock import patch
        from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox
        from .tasks import send_online_request_rejection_sms

        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        rejected = reject_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
            reason="مدرک لازم پیوست نشده است.",
        )
        outbox = OnlineRequestRejectionSMSOutbox.objects.get(online_request=rejected)
        with patch("apps.accounts.sms_backends.send_ghasedak_rejection_sms", return_value={"message_id": "provider-123"}) as sender:
            self.assertEqual(send_online_request_rejection_sms.run(outbox.pk), "sent")
            self.assertEqual(send_online_request_rejection_sms.run(outbox.pk), "skipped")
        outbox.refresh_from_db()
        self.assertEqual(outbox.status, OnlineRequestRejectionSMSOutbox.Status.SENT)
        self.assertEqual(outbox.provider_message_id, "provider-123")
        self.assertEqual(sender.call_count, 1)
        self.assertEqual(rejected.__class__.objects.get(pk=rejected.pk).status, OnlineRequest.Status.REJECTED)

    def test_rejection_sms_ambiguous_provider_result_is_not_automatically_retried(self):
        from unittest.mock import patch
        from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox
        from .tasks import send_online_request_rejection_sms, dispatch_pending_online_request_rejection_sms

        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        rejected = reject_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
            reason="مدرک لازم پیوست نشده است.",
        )
        outbox = OnlineRequestRejectionSMSOutbox.objects.get(online_request=rejected)
        with patch("apps.accounts.sms_backends.send_ghasedak_rejection_sms", side_effect=RuntimeError("network timeout")):
            self.assertEqual(send_online_request_rejection_sms.run(outbox.pk), "unknown")
        outbox.refresh_from_db()
        self.assertEqual(outbox.status, OnlineRequestRejectionSMSOutbox.Status.UNKNOWN)
        self.assertEqual(dispatch_pending_online_request_rejection_sms.run()["checked"], 0)
        rejected.refresh_from_db()
        self.assertEqual(rejected.status, OnlineRequest.Status.REJECTED)

    def test_failed_rejection_sms_can_be_retried_once_by_staff(self):
        from unittest.mock import patch
        from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox
        from .online_request_rejection_sms_services import retry_online_request_rejection_sms

        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        rejected = reject_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
            reason="مدرک لازم پیوست نشده است.",
        )
        outbox = OnlineRequestRejectionSMSOutbox.objects.get(online_request=rejected)
        OnlineRequestRejectionSMSOutbox.objects.filter(pk=outbox.pk).update(
            status=OnlineRequestRejectionSMSOutbox.Status.FAILED,
            last_error="provider rejected",
        )
        with patch("apps.secretariat.online_request_rejection_sms_services.enqueue_online_request_rejection_sms") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                retried = retry_online_request_rejection_sms(
                    online_request_id=rejected.pk,
                    actor=self.staff_user,
                )
        outbox.refresh_from_db()
        self.assertEqual(retried.pk, outbox.pk)
        self.assertEqual(outbox.status, OnlineRequestRejectionSMSOutbox.Status.PENDING)
        self.assertEqual(outbox.last_retried_by_id, self.staff_user.pk)
        self.assertIsNotNone(outbox.last_retried_at)
        enqueue.assert_called_once_with(outbox.pk)

    def test_request_can_be_rejected_with_reason(self):
        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        rejected = reject_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
            reason="مدرک لازم پیوست نشده است.",
        )
        self.assertEqual(rejected.status, OnlineRequest.Status.REJECTED)
        self.assertIn("مدرک لازم", rejected.decision_note)
        self.assertTrue(rejected.events.filter(event_type="rejected").exists())

    def test_pdf_attachment_is_stored_in_private_storage(self):
        file_field = OnlineRequestAttachment._meta.get_field("file")
        original_storage = file_field.storage
        with TemporaryDirectory() as storage_dir:
            file_field.storage = FileSystemStorage(location=storage_dir, base_url=None)
            try:
                uploaded = SimpleUploadedFile(
                    "request.pdf",
                    _minimal_valid_pdf(),
                    content_type="application/pdf",
                )
                online_request = self.create_request(files=[uploaded])
                attachment = online_request.attachments.get()
                self.assertEqual(attachment.original_name, "request.pdf")
                self.assertEqual(len(attachment.sha256), 64)
                self.assertTrue(attachment.file.storage.exists(attachment.file.name))
            finally:
                file_field.storage = original_storage

    def _create_pending_tracking_outbox(self) :
        online_request = self.create_request()

        outbox, _ = OnlineRequestTrackingSMSOutbox.objects.get_or_create(
            online_request = online_request,
            defaults = {
                "destination_mobile" : "09121112233",
                "tracking_code" : online_request.reference_code,
            },
        )

        outbox.destination_mobile = "09121112233"
        outbox.tracking_code = online_request.reference_code
        outbox.status = OnlineRequestTrackingSMSOutbox.Status.PENDING
        outbox.attempt_count = 0
        outbox.save()

        return outbox

    @patch("apps.secretariat.tasks.send_online_request_tracking_sms.apply_async")
    def test_dispatcher_requeues_stale_pending_outbox(self, mock_apply_async) :
        outbox = self._create_pending_tracking_outbox()

        outbox.last_enqueued_at = timezone.now() - timedelta(minutes = 6)
        outbox.save(update_fields = ["last_enqueued_at"])

        result = dispatch_pending_online_request_tracking_sms.run()

        outbox.refresh_from_db()

        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["enqueued"], 1)
        self.assertIsNotNone(outbox.last_enqueued_at)
        mock_apply_async.assert_called_once_with(
            args = [outbox.pk],
            retry = True,
        )

    @patch("apps.secretariat.tasks.send_online_request_tracking_sms.apply_async")
    def test_pending_outbox_is_not_enqueued_repeatedly_within_cooldown(
            self,
            mock_apply_async,
    ) :
        outbox = self._create_pending_tracking_outbox()

        first_result = enqueue_online_request_tracking_sms(outbox.pk)
        second_result = enqueue_online_request_tracking_sms(outbox.pk)

        self.assertTrue(first_result)
        self.assertFalse(second_result)

        mock_apply_async.assert_called_once_with(
            args = [outbox.pk],
            retry = True,
        )

    @patch("apps.accounts.sms_backends.send_ghasedak_tracking_sms")
    def test_tracking_sms_is_sent_only_once(self, mock_send) :
        outbox = self._create_pending_tracking_outbox()

        mock_send.return_value = {"message_id" : "123456"}

        first_result = send_online_request_tracking_sms.run(outbox.pk)
        second_result = send_online_request_tracking_sms.run(outbox.pk)

        outbox.refresh_from_db()

        self.assertEqual(first_result, "sent")
        self.assertEqual(second_result, "skipped")
        self.assertEqual(outbox.status, OnlineRequestTrackingSMSOutbox.Status.SENT)
        self.assertEqual(outbox.attempt_count, 1)
        self.assertEqual(outbox.provider_message_id, "123456")

        mock_send.assert_called_once_with(
            mobile = "09121112233",
            tracking_code = outbox.tracking_code,
            member_type = "lawyer",
        )
    @patch("apps.accounts.sms_backends.urlopen")
    def test_trainee_tracking_sms_uses_trainee_salutation(self, mock_urlopen):
        from urllib.parse import parse_qs
        from django.test import override_settings

        outbox = self._create_pending_tracking_outbox()

        # تبدیل عضو آزمایشی از وکیل به کارآموز
        profile = outbox.online_request.member_profile
        profile.member_type = "trainee"
        profile.save(update_fields=["member_type"])

        # شبیه‌سازی پاسخ موفق قاصدک
        mock_response = mock_urlopen.return_value.__enter__.return_value
        mock_response.status = 200
        mock_response.read.return_value = (
            b'{"result":"success","messageids":"987654","message":"OK"}'
        )
        # جلوگیری از ارسال پیامک واقعی
        with override_settings(
            SMS_DELIVERY_MODE="ghasedak",
            GHASEDAK_API_KEY="test-api-key",
            GHASEDAK_SENDER_NUMBER="1000",
        ):
            result = send_online_request_tracking_sms.run(outbox.pk)

        outbox.refresh_from_db()

        self.assertEqual(result, "sent")
        self.assertEqual(
            outbox.status,
            OnlineRequestTrackingSMSOutbox.Status.SENT,
        )
        self.assertEqual(outbox.provider_message_id, "987654")
        self.assertEqual(outbox.attempt_count, 1)

        # بررسی متن واقعی ساخته‌شده توسط SMS Backend
        request = mock_urlopen.call_args.args[0]
        payload = parse_qs(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, "https://api.parsasms.com/v2/sms/send/simple")
        self.assertEqual(payload["sender"], ["1000"])
        message = payload["message"][0]

        self.assertTrue(
            message.startswith(
                "کارآموز محترم، درخواست شما در سامانه ابلاغ "
                "کانون وکلای دادگستری همدان ثبت شد."
            )
        )
        self.assertIn(
            f"کد پیگیری: {outbox.tracking_code}",
            message,
        )
        self.assertIn(
            "برای پیگیری درخواست، این کد را نزد خود نگه دارید.",
            message,
        )
        self.assertTrue(message.endswith("لغو11"))

        mock_urlopen.assert_called_once()
    @patch("apps.accounts.sms_backends.send_ghasedak_tracking_sms")
    def test_rejected_tracking_sms_is_marked_failed(self, mock_send) :
        outbox = self._create_pending_tracking_outbox()

        mock_send.side_effect = GhasedakRejectedError("Rejected")

        result = send_online_request_tracking_sms.run(outbox.pk)

        outbox.refresh_from_db()

        self.assertEqual(result, "failed")
        self.assertEqual(outbox.status, OnlineRequestTrackingSMSOutbox.Status.FAILED)
        self.assertEqual(outbox.attempt_count, 1)
        mock_send.assert_called_once()

    @patch("apps.accounts.sms_backends.send_ghasedak_tracking_sms")
    def test_ambiguous_tracking_sms_is_marked_unknown(self, mock_send) :
        outbox = self._create_pending_tracking_outbox()

        mock_send.side_effect = RuntimeError("Connection failed")

        result = send_online_request_tracking_sms.run(outbox.pk)

        outbox.refresh_from_db()

        self.assertEqual(result, "unknown:RuntimeError")
        self.assertEqual(outbox.status, OnlineRequestTrackingSMSOutbox.Status.UNKNOWN)
        self.assertEqual(outbox.attempt_count, 1)
        mock_send.assert_called_once()

