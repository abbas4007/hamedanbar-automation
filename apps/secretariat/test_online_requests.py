from __future__ import annotations

from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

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

    def create_request(self, *, files=None):
        return submit_online_request(
            member_profile=self.member_profile,
            actor=self.member_user,
            subject="درخواست آزمایشی",
            body_html="<p class='ql-align-right'>متن <strong>آزمایشی</strong></p>",
            files=files or [],
        )

    def test_member_can_submit_request_and_get_reference_code(self):
        online_request = self.create_request()
        self.assertRegex(online_request.reference_code, r"^HMB-\d{4}-\d{6,}$")
        self.assertEqual(online_request.status, OnlineRequest.Status.SUBMITTED)
        self.assertTrue(online_request.events.filter(event_type="submitted").exists())
        self.assertEqual(online_request.member_profile_id, self.member_profile.pk)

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

    def test_office_staff_can_review_and_convert_request_to_incoming_letter(self):
        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        registered, letter = register_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
            registration_number="TEST-1405-0001",
        )
        self.assertEqual(registered.status, OnlineRequest.Status.REGISTERED)
        self.assertEqual(registered.registered_letter_id, letter.pk)
        self.assertEqual(letter.direction, "incoming")
        self.assertEqual(letter.status, "registered")
        self.assertEqual(letter.sender_reference_number, online_request.reference_code)
        self.assertTrue(letter.deliveries.filter(recipient_unit=self.secretariat_unit).exists())

    def test_request_cannot_be_registered_twice(self):
        online_request = self.create_request()
        start_online_request_review(request_id=online_request.pk, actor=self.staff_user)
        register_online_request(
            request_id=online_request.pk,
            actor=self.staff_user,
            registration_number="TEST-1405-0002",
        )
        with self.assertRaises(ValidationError):
            register_online_request(
                request_id=online_request.pk,
                actor=self.staff_user,
                registration_number="TEST-1405-0003",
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
