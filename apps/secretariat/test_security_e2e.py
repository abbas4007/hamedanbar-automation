from __future__ import annotations

import zlib
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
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
from apps.secretariat.models import (
    Delivery,
    Letter,
    LetterAttachment,
    OnlineRequest,
    OnlineRequestAttachment,
    OnlineRequestEvent,
)
from apps.secretariat.member_delivery_services import (
    mark_member_delivery_viewed,
    send_registered_letter_to_member,
)
from apps.secretariat.online_request_services import submit_online_request

User = get_user_model()


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(kind)
    checksum = zlib.crc32(payload, checksum) & 0xFFFFFFFF
    return len(payload).to_bytes(4, "big") + kind + payload + checksum.to_bytes(4, "big")


def _valid_png() -> bytes:
    ihdr = (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    image_data = zlib.compress(b"\x00\x10\x20\x30")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", image_data)
        + _png_chunk(b"IEND", b"")
    )


@override_settings(ONLINE_REQUEST_ASSOCIATION_ID=None)
class OnlineRequestHttpSecurityTests(TestCase):
    """HTTP ownership, role, method and upload-limit regression tests."""

    @classmethod
    def setUpTestData(cls):
        cls.members_group, _ = Group.objects.get_or_create(name=MEMBERS_GROUP_NAME)
        cls.employees_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)

        cls.association = Association.objects.create(
            name="کانون تست امنیت درخواست",
            code="ONREQ-SECURITY-E2E",
        )
        cls.secretariat = OrganizationalUnit.objects.create(
            association=cls.association,
            name="دبیرخانه",
            code="secretariat",
        )
        cls.finance = OrganizationalUnit.objects.create(
            association=cls.association,
            name="امور مالی",
            code="finance",
        )

        cls.member_one = User.objects.create_user(
            username="security_request_member_one",
            password="test-password",
        )
        cls.member_one.groups.add(cls.members_group)
        cls.profile_one = MemberProfile.objects.create(
            user=cls.member_one,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="SEC-REQ-1001",
        )

        cls.member_two = User.objects.create_user(
            username="security_request_member_two",
            password="test-password",
        )
        cls.member_two.groups.add(cls.members_group)
        cls.profile_two = MemberProfile.objects.create(
            user=cls.member_two,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="SEC-REQ-1002",
        )

        cls.staff = User.objects.create_user(
            username="security_request_secretariat_staff",
            password="test-password",
        )
        cls.staff.groups.add(cls.employees_group)
        staff_membership = StaffMembership.objects.create(
            user=cls.staff,
            association=cls.association,
            employee_number="SEC-REQ-STAFF-1",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=staff_membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

        cls.finance_staff = User.objects.create_user(
            username="security_request_finance_staff",
            password="test-password",
        )
        cls.finance_staff.groups.add(cls.employees_group)
        finance_membership = StaffMembership.objects.create(
            user=cls.finance_staff,
            association=cls.association,
            employee_number="SEC-REQ-FINANCE-1",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=finance_membership,
            unit=cls.finance,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )

    def setUp(self):
        self.request_one = self._submit(self.profile_one, self.member_one, "موضوع خصوصی وکیل اول")
        self.request_two = self._submit(self.profile_two, self.member_two, "موضوع خصوصی وکیل دوم")

    @staticmethod
    def _submit(profile, actor, subject, files=None):
        return submit_online_request(
            member_profile=profile,
            actor=actor,
            subject=subject,
            body_html="<p>متن محرمانه درخواست</p>",
            files=files or [],
        )

    def test_lawyer_request_list_contains_only_own_requests(self):
        self.client.force_login(self.member_one)
        response = self.client.get(reverse("accounts:lawyer_online_requests"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.request_one.subject)
        self.assertNotContains(response, self.request_two.subject)

    def test_lawyer_cannot_open_another_members_request_by_changing_pk(self):
        self.client.force_login(self.member_one)
        response = self.client.get(
            reverse("accounts:lawyer_online_request_detail", kwargs={"pk": self.request_two.pk})
        )
        self.assertEqual(response.status_code, 404)

    def test_lawyer_cannot_download_attachment_from_another_request(self):
        attachment = OnlineRequestAttachment.objects.create(
            online_request=self.request_two,
            file="online-requests/test/private-other-member.pdf",
            original_name="private-other-member.pdf",
            content_type="application/pdf",
            size=123,
        )
        self.client.force_login(self.member_one)
        response = self.client.post(
            reverse(
                "accounts:lawyer_online_request_attachment_download",
                kwargs={"pk": self.request_one.pk, "attachment_id": attachment.pk},
            )
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            self.request_two.events.filter(
                event_type=OnlineRequestEvent.Type.ATTACHMENT_DOWNLOADED,
                actor=self.member_one,
            ).exists()
        )

    def test_lawyer_cannot_open_another_members_attachment_endpoint(self):
        attachment = OnlineRequestAttachment.objects.create(
            online_request=self.request_two,
            file="online-requests/test/secret.pdf",
            original_name="secret.pdf",
            content_type="application/pdf",
            size=123,
        )
        self.client.force_login(self.member_one)
        response = self.client.post(
            reverse(
                "accounts:lawyer_online_request_attachment_download",
                kwargs={"pk": self.request_two.pk, "attachment_id": attachment.pk},
            )
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            self.request_two.events.filter(
                event_type=OnlineRequestEvent.Type.ATTACHMENT_DOWNLOADED,
                actor=self.member_one,
            ).exists()
        )

    def test_online_request_download_endpoint_is_post_only(self):
        self.client.force_login(self.member_one)
        response = self.client.get(
            reverse(
                "accounts:lawyer_online_request_attachment_download",
                kwargs={"pk": self.request_one.pk, "attachment_id": 999999},
            )
        )
        self.assertEqual(response.status_code, 405)

    def test_anonymous_user_is_redirected_from_request_detail_and_download(self):
        detail = reverse(
            "accounts:lawyer_online_request_detail",
            kwargs={"pk": self.request_one.pk},
        )
        download = reverse(
            "accounts:lawyer_online_request_attachment_download",
            kwargs={"pk": self.request_one.pk, "attachment_id": 999999},
        )
        self.assertEqual(self.client.get(detail).status_code, 302)
        self.assertEqual(self.client.post(download).status_code, 302)

    def test_employee_without_active_secretariat_assignment_cannot_list_or_open_requests(self):
        self.client.force_login(self.finance_staff)
        self.client.raise_request_exception = False
        list_response = self.client.get(reverse("secretariat:online_request_list"))
        detail_response = self.client.get(
            reverse("secretariat:online_request_detail", kwargs={"pk": self.request_one.pk})
        )
        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)

    def test_private_attachment_storage_does_not_expose_public_urls(self):
        for model in (OnlineRequestAttachment, LetterAttachment):
            storage = model._meta.get_field("file").storage
            # FileSystemStorage resolves base_url=None through settings.MEDIA_URL,
            # so base_url may appear as "/" even for private storage. The actual
            # public-URL boundary is the storage.url() implementation, which must
            # refuse to generate a URL for private attachments.
            with self.assertRaisesRegex(ValueError, "private"):
                storage.url("private/test-document.pdf")

    def test_online_request_attachment_download_endpoint_is_post_only_for_staff(self):
        self.client.force_login(self.staff)
        response = self.client.get(
            reverse(
                "secretariat:online_request_attachment_download",
                kwargs={"pk": self.request_one.pk, "attachment_id": 999999},
            )
        )
        self.assertEqual(response.status_code, 405)

    def test_unsupported_file_is_rejected_before_request_or_attachment_creation(self):
        before = OnlineRequest.objects.filter(member_profile=self.profile_one).count()
        uploaded = SimpleUploadedFile("payload.exe", b"MZ\x90\x00fake executable", content_type="image/png")
        with self.assertRaises(ValidationError):
            self._submit(self.profile_one, self.member_one, "نباید ثبت شود", files=[uploaded])
        self.assertEqual(OnlineRequest.objects.filter(member_profile=self.profile_one).count(), before)

    def test_attachment_count_limit_is_checked_before_request_creation(self):
        before = OnlineRequest.objects.filter(member_profile=self.profile_one).count()
        png = _valid_png()
        files = [
            SimpleUploadedFile("one.png", png, content_type="image/png"),
            SimpleUploadedFile("two.png", png, content_type="image/png"),
        ]
        with override_settings(ONLINE_REQUEST_MAX_ATTACHMENTS=1):
            with self.assertRaises(ValidationError):
                self._submit(self.profile_one, self.member_one, "تعداد بیش از حد", files=files)
        self.assertEqual(OnlineRequest.objects.filter(member_profile=self.profile_one).count(), before)

    def test_per_file_size_limit_is_checked_before_request_creation(self):
        before = OnlineRequest.objects.filter(member_profile=self.profile_one).count()
        png = _valid_png()
        uploaded = SimpleUploadedFile("oversized.png", png, content_type="image/png")
        with override_settings(ONLINE_REQUEST_MAX_ATTACHMENT_SIZE=len(png) - 1):
            with self.assertRaises(ValidationError):
                self._submit(self.profile_one, self.member_one, "حجم بیش از حد", files=[uploaded])
        self.assertEqual(OnlineRequest.objects.filter(member_profile=self.profile_one).count(), before)

    def test_total_attachment_size_limit_is_checked_before_request_creation(self):
        before = OnlineRequest.objects.filter(member_profile=self.profile_one).count()
        png = _valid_png()
        files = [
            SimpleUploadedFile("one.png", png, content_type="image/png"),
            SimpleUploadedFile("two.png", png, content_type="image/png"),
        ]
        with override_settings(ONLINE_REQUEST_MAX_TOTAL_SIZE=(len(png) * 2) - 1):
            with self.assertRaises(ValidationError):
                self._submit(self.profile_one, self.member_one, "مجموع بیش از حد", files=files)
        self.assertEqual(OnlineRequest.objects.filter(member_profile=self.profile_one).count(), before)


class MemberNoticeSecurityBoundaryTests(TestCase):
    """Checks account-role boundaries for lawyer notices and attachment access."""

    @classmethod
    def setUpTestData(cls):
        cls.members_group, _ = Group.objects.get_or_create(name=MEMBERS_GROUP_NAME)
        cls.employees_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        cls.association = Association.objects.create(
            name="کانون تست امنیت کارتابل اعضا",
            code="MEMBER-SECURITY-E2E",
        )
        cls.secretariat = OrganizationalUnit.objects.create(
            association=cls.association,
            name="دبیرخانه",
            code="secretariat",
        )
        cls.manager = User.objects.create_user(
            username="notice_security_manager",
            password="test-password",
        )
        cls.manager.groups.add(cls.employees_group)
        membership = StaffMembership.objects.create(
            user=cls.manager,
            association=cls.association,
            employee_number="NOTICE-SEC-MGR",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_primary=True,
            is_active=True,
        )

        cls.member_one = User.objects.create_user(
            username="notice_security_member_one",
            password="test-password",
        )
        cls.member_one.groups.add(cls.members_group)
        cls.profile_one = MemberProfile.objects.create(
            user=cls.member_one,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="NOTICE-1001",
        )
        cls.member_two = User.objects.create_user(
            username="notice_security_member_two",
            password="test-password",
        )
        cls.member_two.groups.add(cls.members_group)
        cls.profile_two = MemberProfile.objects.create(
            user=cls.member_two,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="NOTICE-1002",
        )

        cls.hybrid_staff = User.objects.create_user(
            username="notice_security_hybrid_staff",
            password="test-password",
        )
        cls.hybrid_staff.groups.add(cls.employees_group)
        cls.hybrid_membership = StaffMembership.objects.create(
            user=cls.hybrid_staff,
            association=cls.association,
            employee_number="NOTICE-SEC-HYBRID",
            status=StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership=cls.hybrid_membership,
            unit=cls.secretariat,
            role=UnitAssignment.Role.STAFF,
            is_primary=True,
            is_active=True,
        )
        cls.hybrid_profile = MemberProfile.objects.create(
            user=cls.hybrid_staff,
            member_type=MemberProfile.MemberType.LAWYER,
            license_number="NOTICE-HYBRID-1",
        )

    def _make_notice(self, profile, registration_number):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number=registration_number,
            subject=f"ابلاغ امنیتی {registration_number}",
            body="محتوای خصوصی ابلاغ",
            sender_name="مرجع آزمایشی",
            created_by=self.manager,
            registered_by=self.manager,
            registered_at=timezone.now(),
        )
        parent = Delivery.objects.create(
            letter=letter,
            recipient_unit=self.secretariat,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        child = send_registered_letter_to_member(
            parent_delivery_id=parent.pk,
            member_profile_id=profile.pk,
            actor=self.manager,
        )
        return letter, parent, child

    def test_staff_account_with_profile_but_without_members_group_cannot_open_lawyer_portal(self):
        self.client.force_login(self.hybrid_staff)
        self.client.raise_request_exception = False
        response = self.client.get(reverse("accounts:lawyer_dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_staff_profile_without_members_group_cannot_be_selected_as_notice_recipient(self):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="NOTICE-SEC-HYBRID-REJECT",
            subject="نامه برای آزمون نقش",
            body="متن",
            sender_name="مرجع آزمایشی",
            created_by=self.manager,
            registered_by=self.manager,
            registered_at=timezone.now(),
        )
        parent = Delivery.objects.create(
            letter=letter,
            recipient_unit=self.secretariat,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        with self.assertRaises(ValidationError):
            send_registered_letter_to_member(
                parent_delivery_id=parent.pk,
                member_profile_id=self.hybrid_profile.pk,
                actor=self.manager,
            )

    def test_member_search_does_not_return_staff_profile_without_members_group(self):
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number="NOTICE-SEARCH-ROLE-BOUNDARY",
            subject="نامه برای جستجوی نقش",
            body="متن",
            sender_name="مرجع آزمایشی",
            created_by=self.manager,
            registered_by=self.manager,
            registered_at=timezone.now(),
        )
        parent = Delivery.objects.create(
            letter=letter,
            recipient_unit=self.secretariat,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("secretariat:member_search", args=(parent.pk,)),
            {"q": "NOTICE-HYBRID-1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"], [])

    def test_staff_profile_without_members_group_is_rejected_by_member_service(self):
        letter, parent, _ = self._make_notice(self.profile_one, "NOTICE-SERVICE-BOUNDARY")
        direct_delivery = Delivery.objects.create(
            letter=letter,
            parent_delivery=parent,
            recipient_user=self.hybrid_staff,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        with self.assertRaises(ValidationError):
            mark_member_delivery_viewed(delivery_id=direct_delivery.pk, actor=self.hybrid_staff)

    def test_member_cannot_download_attachment_from_another_members_notice(self):
        _letter_one, _parent_one, delivery_one = self._make_notice(
            self.profile_one, "NOTICE-CROSS-1001"
        )
        _letter_two, _parent_two, delivery_two = self._make_notice(
            self.profile_two, "NOTICE-CROSS-1002"
        )
        attachment = LetterAttachment.objects.create(
            letter=delivery_two.letter,
            file="letters/security/cross-member.pdf",
            original_name="cross-member.pdf",
            uploaded_by=self.manager,
        )
        self.client.force_login(self.member_one)
        response = self.client.post(
            reverse(
                "accounts:lawyer_attachment_download",
                kwargs={"delivery_id": delivery_two.pk, "attachment_id": attachment.pk},
            )
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            delivery_two.events.filter(
                event_type="attachment_downloaded",
                actor=self.member_one,
            ).exists()
        )

    def test_member_must_open_notice_before_downloading_attachment(self):
        _letter, _parent, delivery = self._make_notice(
            self.profile_one, "NOTICE-READ-BEFORE-DOWNLOAD"
        )
        attachment = LetterAttachment.objects.create(
            letter=delivery.letter,
            file="letters/security/not-opened-yet.pdf",
            original_name="not-opened-yet.pdf",
            uploaded_by=self.manager,
        )
        self.client.force_login(self.member_one)
        response = self.client.post(
            reverse(
                "accounts:lawyer_attachment_download",
                kwargs={"delivery_id": delivery.pk, "attachment_id": attachment.pk},
            )
        )
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(delivery.read_at)
        self.assertFalse(
            delivery.events.filter(
                event_type="attachment_downloaded",
                actor=self.member_one,
            ).exists()
        )

    def test_authorized_member_can_download_own_attachment_after_opening_notice(self):
        _letter, _parent, delivery = self._make_notice(
            self.profile_one, "NOTICE-AUTHORIZED-DOWNLOAD"
        )
        file_field = LetterAttachment._meta.get_field("file")
        original_storage = file_field.storage
        with TemporaryDirectory() as storage_dir:
            file_field.storage = FileSystemStorage(location=storage_dir, base_url=None)
            try:
                response = None
                attachment = LetterAttachment.objects.create(
                    letter=delivery.letter,
                    file=SimpleUploadedFile(
                        "authorized.pdf",
                        b"private test bytes for authenticated download",
                        content_type="application/pdf",
                    ),
                    original_name="authorized.pdf",
                    content_type="application/pdf",
                    uploaded_by=self.manager,
                )
                self.client.force_login(self.member_one)
                detail_response = self.client.get(
                    reverse("accounts:lawyer_delivery_detail", kwargs={"pk": delivery.pk})
                )
                self.assertEqual(detail_response.status_code, 200)

                response = self.client.post(
                    reverse(
                        "accounts:lawyer_attachment_download",
                        kwargs={"delivery_id": delivery.pk, "attachment_id": attachment.pk},
                    )
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("attachment", response["Content-Disposition"].lower())
                self.assertTrue(
                    delivery.events.filter(
                        event_type="attachment_downloaded",
                        actor=self.member_one,
                        metadata__attachment_id=attachment.pk,
                    ).exists()
                )




            finally :

                if response is not None :

                    for closer in getattr(response, "_resource_closers", ()) :

                        try :

                            closer()

                        except Exception :

                            pass

                    if hasattr(response, "_resource_closers") :
                        response._resource_closers.clear()

                file_field.storage = original_storage

    def test_member_attachment_download_is_post_only(self):
        _letter, _parent, delivery = self._make_notice(
            self.profile_one, "NOTICE-POST-ONLY"
        )
        self.client.force_login(self.member_one)
        response = self.client.get(
            reverse(
                "accounts:lawyer_attachment_download",
                kwargs={"delivery_id": delivery.pk, "attachment_id": 999999},
            )
        )
        self.assertEqual(response.status_code, 405)
