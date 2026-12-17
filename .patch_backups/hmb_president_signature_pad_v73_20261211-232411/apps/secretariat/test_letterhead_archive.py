import base64
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .forms import OutgoingLetterIntakeForm
from .letter_archive_services import archive_letter, letter_ready_for_archive, reopen_archived_letter
from .models import AssociationLetterheadSettings, Delivery, DeliveryEvent, Letter
from .services import complete_delivery, register_letter

User = get_user_model()
PNG_BYTES = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAC0lEQVR4nGNgQAcAABIAAXfx+gAAAAAASUVORK5CYII=")


class LetterheadAndArchiveTests(TestCase):
    def setUp(self):
        self.private_root = tempfile.TemporaryDirectory()
        self.media_root = tempfile.TemporaryDirectory()
        self.settings_context = override_settings(
            PRIVATE_MEDIA_ROOT=self.private_root.name,
            MEDIA_ROOT=self.media_root.name,
        )
        self.settings_context.enable()

        self.association = Association.objects.create(
            name="کانون آزمون امضا و بایگانی", code="LETTERHEAD-ARCHIVE-TEST"
        )
        self.secretariat = OrganizationalUnit.objects.create(
            association=self.association, name="دبیرخانه", code="secretariat"
        )
        self.employee_group, _ = Group.objects.get_or_create(name=EMPLOYEES_GROUP_NAME)
        self.manager = self._create_staff("letterhead-manager", UnitAssignment.Role.UNIT_MANAGER)
        self.staff = self._create_staff("letterhead-staff", UnitAssignment.Role.STAFF)

    def tearDown(self):
        self.settings_context.disable()
        self.private_root.cleanup()
        self.media_root.cleanup()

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

    def _registered_incoming(self, number="ARCHIVE-001", status=Delivery.Status.COMPLETED):
        now = timezone.now()
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.INCOMING,
            status=Letter.Status.REGISTERED,
            registration_number=number,
            subject="نامه آزمایشی بایگانی",
            sender_name="مرجع آزمایشی",
            created_by=self.manager,
            registered_by=self.manager,
            registered_at=now,
        )
        delivery = Delivery.objects.create(
            letter=letter,
            recipient_unit=self.secretariat,
            assigned_by=self.manager,
            status=status,
            completed_at=now if status == Delivery.Status.COMPLETED else None,
        )
        return letter, delivery

    def test_outgoing_form_no_longer_asks_for_per_letter_signatory(self):
        form = OutgoingLetterIntakeForm(user=self.manager)
        self.assertNotIn("signatory_name", form.fields)
        self.assertNotIn("signatory_title", form.fields)

    def test_registration_freezes_official_signatory_and_asset_names(self):
        signature = SimpleUploadedFile("president-signature.png", PNG_BYTES, content_type="image/png")
        settings = AssociationLetterheadSettings.objects.create(
            association=self.association,
            president_name="دکتر رئیس آزمون",
            president_title="رئیس کانون وکلای دادگستری استان همدان",
            signature_image=signature,
            updated_by=self.manager,
        )
        letter = Letter.objects.create(
            association=self.association,
            direction=Letter.Direction.OUTGOING,
            status=Letter.Status.DRAFT,
            subject="نامه صادره آزمون امضای ثابت",
            origin_unit=self.secretariat,
            recipient_organization="سازمان مقصد",
            created_by=self.manager,
        )

        registered, _delivery = register_letter(
            letter_id=letter.pk,
            actor=self.manager,
            registration_number="OUT-ARCHIVE-001",
            intake_unit_id=self.secretariat.pk,
        )
        registered.refresh_from_db()
        settings.refresh_from_db()
        self.assertEqual(registered.signatory_name, "دکتر رئیس آزمون")
        self.assertEqual(registered.signatory_title, settings.president_title)
        self.assertEqual(registered.president_signature_snapshot.name, settings.signature_image.name)

        original_snapshot = registered.president_signature_snapshot.name
        settings.signature_image = SimpleUploadedFile(
            "new-president-signature.png", PNG_BYTES, content_type="image/png"
        )
        settings.president_name = "رئیس جدید"
        settings.save()
        registered.refresh_from_db()
        self.assertEqual(registered.president_signature_snapshot.name, original_snapshot)
        self.assertEqual(registered.signatory_name, "دکتر رئیس آزمون")
        self.assertTrue(settings.signature_image.storage.exists(original_snapshot))

    def test_archive_requires_all_delivery_branches_to_be_resolved(self):
        letter, root = self._registered_incoming("ARCHIVE-002")
        child = Delivery.objects.create(
            letter=letter,
            parent_delivery=root,
            recipient_user=self.staff,
            assigned_by=self.manager,
            status=Delivery.Status.PENDING,
        )
        root.status = Delivery.Status.FORWARDED
        root.save(update_fields=("status",))
        self.assertFalse(letter_ready_for_archive(letter))
        child.status = Delivery.Status.COMPLETED
        child.completed_at = timezone.now()
        child.save(update_fields=("status", "completed_at"))
        self.assertTrue(letter_ready_for_archive(letter))

    def test_archive_and_reopen_keep_same_letter_and_append_audit_events(self):
        letter, leaf = self._registered_incoming("ARCHIVE-003")
        archived = archive_letter(letter_id=letter.pk, actor=self.manager)
        self.assertEqual(archived.pk, letter.pk)
        self.assertEqual(archived.status, Letter.Status.ARCHIVED)
        self.assertEqual(archived.archived_by_id, self.manager.pk)
        self.assertTrue(DeliveryEvent.objects.filter(
            delivery=leaf, event_type=DeliveryEvent.Type.ARCHIVED, actor=self.manager
        ).exists())

        reopened, new_delivery = reopen_archived_letter(
            letter_id=letter.pk, actor=self.manager, reason="نیاز به بررسی تکمیلی"
        )
        self.assertEqual(reopened.pk, letter.pk)
        self.assertEqual(reopened.status, Letter.Status.REGISTERED)
        self.assertIsNone(reopened.archived_at)
        self.assertEqual(new_delivery.parent_delivery_id, leaf.pk)
        self.assertEqual(new_delivery.recipient_unit_id, self.secretariat.pk)
        self.assertEqual(new_delivery.status, Delivery.Status.PENDING)
        self.assertTrue(DeliveryEvent.objects.filter(
            delivery=leaf, event_type=DeliveryEvent.Type.REOPENED, actor=self.manager
        ).exists())
        self.assertTrue(DeliveryEvent.objects.filter(
            delivery=new_delivery, event_type=DeliveryEvent.Type.CREATED, actor=self.manager
        ).exists())


    def test_archived_letter_delivery_cannot_be_completed_again(self):
        letter, delivery = self._registered_incoming("ARCHIVE-006")
        letter.status = Letter.Status.ARCHIVED
        letter.archived_at = timezone.now()
        letter.archived_by = self.manager
        letter.save(update_fields=("status", "archived_at", "archived_by"))
        delivery.status = Delivery.Status.IN_PROGRESS
        delivery.completed_at = None
        delivery.save(update_fields=("status", "completed_at"))
        with self.assertRaises(ValidationError):
            complete_delivery(delivery_id=delivery.pk, actor=self.manager)

    def test_regular_staff_cannot_archive_letter(self):
        letter, _delivery = self._registered_incoming("ARCHIVE-004")
        with self.assertRaises(PermissionDenied):
            archive_letter(letter_id=letter.pk, actor=self.staff)

    def test_unresolved_returned_leaf_is_not_ready_for_archive(self):
        letter, delivery = self._registered_incoming(
            "ARCHIVE-005", status=Delivery.Status.RETURNED
        )
        self.assertFalse(letter_ready_for_archive(letter))
