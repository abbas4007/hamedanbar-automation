from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.accounts.managers import EMPLOYEES_GROUP_NAME
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from .forms import RegistrationForm
from .models import (
    Delivery,
    DeliveryEvent,
    Letter,
    LetterAttachment,
    LetterCancellation,
)

from .normalization import normalize_registration_number
from .services import (
    assign_delivery_to_employee,
    complete_delivery,
    create_draft_letter,
    mark_delivery_received,
    mark_delivery_viewed,
    record_attachment_download,
    register_letter,
    return_delivery,
    route_delivery_to_unit,
    start_delivery_work,
    cancel_registered_letter,
)

User = get_user_model()


class SecretariatCoreModelTests(TestCase) :
    def setUp(self) :
        self.association = Association.objects.create(name = "کانون همدان", code = "HAM")
        self.other_association = Association.objects.create(name = "کانون دیگر", code = "OTHER")
        self.unit = OrganizationalUnit.objects.create(
            association = self.association,
            name = "دبیرخانه",
            code = "secretariat",
        )
        self.other_unit = OrganizationalUnit.objects.create(
            association = self.other_association,
            name = "واحد دیگر",
            code = "other-unit",
        )
        self.user = User.objects.create_user(
            username = "secretariat-user",
            password = "test-password",
        )
        self.letter = Letter.objects.create(
            association = self.association,
            direction = Letter.Direction.INCOMING,
            subject = "ابلاغ آزمایشی",
            sender_name = "دادسرای انتظامی",
            created_by = self.user,
        )

    def test_letter_rejects_origin_unit_from_another_association(self) :
        letter = Letter(
            association = self.association,
            direction = Letter.Direction.OUTGOING,
            subject = "نامه صادره",
            origin_unit = self.other_unit,
            created_by = self.user,
        )
        with self.assertRaises(ValidationError) :
            letter.full_clean()

    def test_registered_letter_requires_registration_metadata(self) :
        self.letter.status = Letter.Status.REGISTERED
        with self.assertRaises(ValidationError) :
            self.letter.full_clean()

    def test_registration_number_is_unique_within_association(self) :
        self.letter.registration_number = "1405/100"
        self.letter.status = Letter.Status.REGISTERED
        self.letter.registered_by = self.user
        from django.utils import timezone
        self.letter.registered_at = timezone.now()
        self.letter.full_clean()
        self.letter.save()

        duplicate = Letter(
            association = self.association,
            direction = Letter.Direction.INCOMING,
            status = Letter.Status.REGISTERED,
            registration_number = "1405/100",
            subject = "نامه تکراری",
            sender_name = "مرجع قضایی",
            created_by = self.user,
            registered_by = self.user,
            registered_at = timezone.now(),
        )
        with self.assertRaises(ValidationError) :
            duplicate.full_clean()

    def test_registration_number_normalized_key_is_saved_with_display_value(self) :
        self.letter.registration_number = " ۱۴۰۵ / ۱۲۳۴‌ "
        self.letter.save(update_fields = ("registration_number",))
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.registration_number, "۱۴۰۵ / ۱۲۳۴")
        self.assertEqual(self.letter.registration_number_normalized, "1405/1234")

    def test_database_unique_constraint_rejects_equivalent_number_spellings(self) :
        self.letter.registration_number = "۱۴۰۵/۱۲۳۴"
        self.letter.save(update_fields = ("registration_number",))

        with self.assertRaises(IntegrityError) :
            with transaction.atomic() :
                Letter.objects.create(
                    association = self.association,
                    direction = Letter.Direction.INCOMING,
                    registration_number = "1405/12‌34",
                    subject = "شماره ثبت معادل",
                    sender_name = "مرجع قضایی",
                    created_by = self.user,
                )

    def test_registration_form_detects_duplicate_after_normalization(self) :
        self.letter.registration_number = "۱۴۰۵/۱۲۳۴"
        self.letter.save(update_fields = ("registration_number",))

        form = RegistrationForm(
            data = {"registration_number" : "1405 / 12\u200c34"},
            association_id = self.association.pk,
        )
        self.assertTrue(form.is_valid(), form.errors.as_json())
        self.assertEqual(form.cleaned_data.get("registration_number", ""), "")

    def test_registration_number_normalizer_handles_digit_scripts_and_invisibles(self) :
        self.assertEqual(
            normalize_registration_number("۱۴۰۵ / ۱۲۳۴‎"),
            "1405/1234",
        )
        self.assertEqual(
            normalize_registration_number("١٤٠٥‌/١٢٣٤"),
            "1405/1234",
        )
        self.assertEqual(
            normalize_registration_number("ham-1405"),
            "HAM-1405",
        )

    def test_letter_defaults_to_unit_visibility(self) :
        self.assertEqual(self.letter.confidentiality, Letter.Confidentiality.UNIT)

    def test_letter_accepts_confidential_visibility(self) :
        letter = Letter(
            association = self.association,
            direction = Letter.Direction.INCOMING,
            subject = "نامه محرمانه",
            sender_name = "مرجع آزمایشی",
            confidentiality = Letter.Confidentiality.CONFIDENTIAL,
            created_by = self.user,
        )
        letter.full_clean()
        self.assertEqual(letter.confidentiality, Letter.Confidentiality.CONFIDENTIAL)

    def test_delivery_requires_exactly_one_recipient(self) :
        no_recipient = Delivery(
            letter = self.letter,
            assigned_by = self.user,
        )
        with self.assertRaises(ValidationError) :
            no_recipient.full_clean()

        two_recipients = Delivery(
            letter = self.letter,
            recipient_unit = self.unit,
            recipient_user = self.user,
            assigned_by = self.user,
        )
        with self.assertRaises(ValidationError) :
            two_recipients.full_clean()

    def test_delivery_rejects_unit_from_another_association(self) :
        delivery = Delivery(
            letter = self.letter,
            recipient_unit = self.other_unit,
            assigned_by = self.user,
        )
        with self.assertRaises(ValidationError) :
            delivery.full_clean()

    def test_child_delivery_must_reference_same_letter(self) :
        parent = Delivery.objects.create(
            letter = self.letter,
            recipient_unit = self.unit,
            assigned_by = self.user,
        )
        other_letter = Letter.objects.create(
            association = self.association,
            direction = Letter.Direction.INCOMING,
            subject = "نامه دوم",
            sender_name = "دادگاه",
            created_by = self.user,
        )
        child = Delivery(
            letter = other_letter,
            parent_delivery = parent,
            recipient_user = self.user,
            assigned_by = self.user,
        )
        with self.assertRaises(ValidationError) :
            child.full_clean()

    def test_delivery_event_is_append_only(self) :
        delivery = Delivery.objects.create(
            letter = self.letter,
            recipient_unit = self.unit,
            assigned_by = self.user,
        )
        event = DeliveryEvent.objects.create(
            delivery = delivery,
            event_type = DeliveryEvent.Type.CREATED,
            actor = self.user,
        )

        event.description = "تلاش برای تغییر"
        with self.assertRaises(ValidationError) :
            event.save()

        with self.assertRaises(ValidationError) :
            event.delete()


class SecretariatWorkflowServiceTests(TestCase) :
    def setUp(self) :
        self.association = Association.objects.create(
            name = "کانون وکلای همدان",
            code = "HAM-WORKFLOW",
        )
        self.secretariat = OrganizationalUnit.objects.create(
            association = self.association,
            name = "دبیرخانه",
            code = "secretariat",
        )
        self.court = OrganizationalUnit.objects.create(
            association = self.association,
            name = "دادگاه انتظامی",
            code = "disciplinary_court",
        )
        self.other_association = Association.objects.create(
            name = "کانون دیگر",
            code = "OTHER-WORKFLOW",
        )
        self.other_unit = OrganizationalUnit.objects.create(
            association = self.other_association,
            name = "واحد دیگر",
            code = "other",
        )

        self.employee_group, _ = Group.objects.get_or_create(
            name = EMPLOYEES_GROUP_NAME
        )
        self.secretary = self._create_staff(
            username = "workflow_secretary",
            unit = self.secretariat,
            role = UnitAssignment.Role.UNIT_MANAGER,
        )
        self.court_operator = self._create_staff(
            username = "workflow_court_operator",
            unit = self.court,
            role = UnitAssignment.Role.UNIT_MANAGER,
        )
        self.court_employee = self._create_staff(
            username = "workflow_court_employee",
            unit = self.court,
        )

    def _create_staff(self, *, username, unit, role=UnitAssignment.Role.STAFF) :
        user = User.objects.create_user(
            username = username,
            password = "test-password",
        )
        user.groups.add(self.employee_group)
        membership = StaffMembership.objects.create(
            user = user,
            association = unit.association,
            employee_number = username,
            status = StaffMembership.Status.ACTIVE,
        )
        UnitAssignment.objects.create(
            membership = membership,
            unit = unit,
            title = "کارمند آزمایشی",
            role = role,
            is_primary = True,
            is_active = True,
        )
        return user

    def _create_draft_letter(self, *, subject="ابلاغ آزمایشی") :
        return Letter.objects.create(
            association = self.association,
            direction = Letter.Direction.INCOMING,
            status = Letter.Status.DRAFT,
            subject = subject,
            sender_name = "مرجع قضایی آزمایشی",
            created_by = self.secretary,
        )

    def _register_letter(self, *, subject="ابلاغ آزمایشی", number="1405/100") :
        letter = self._create_draft_letter(subject = subject)
        registered, intake_delivery = register_letter(
            letter_id = letter.pk,
            actor = self.secretary,
            registration_number = number,
            intake_unit_id = self.secretariat.pk,
        )
        return registered, intake_delivery

    def _route_to_court(self, *, number="1405/100") :
        letter, intake_delivery = self._register_letter(number = number)
        court_delivery = route_delivery_to_unit(
            delivery_id = intake_delivery.pk,
            recipient_unit_id = self.court.pk,
            actor = self.secretary,
        )
        return letter, intake_delivery, court_delivery

    def test_cancel_registered_letter_preserves_number_and_cancels_open_deliveries(self) :
        letter, intake_delivery, court_delivery = self._route_to_court(
            number = "1405/CANCEL-001",
        )

        registration_number = letter.registration_number

        previous_statuses = dict(
            Delivery.objects.filter(letter = letter).values_list("pk", "status")
        )

        canceled_letter, cancellation = cancel_registered_letter(
            letter_id = letter.pk,
            actor = self.secretary,
            reason = "  توقف پیگیری پرونده به درخواست مرجع  ",
            ip_address = "127.0.0.1",
            user_agent = "Cancellation test",
        )

        letter.refresh_from_db()
        intake_delivery.refresh_from_db()
        court_delivery.refresh_from_db()

        self.assertEqual(letter.status, Letter.Status.CANCELED)
        self.assertEqual(letter.registration_number, registration_number)

        self.assertEqual(canceled_letter.pk, letter.pk)
        self.assertEqual(cancellation.letter_id, letter.pk)
        self.assertEqual(cancellation.canceled_by_id, self.secretary.pk)
        self.assertEqual(cancellation.reason, "توقف پیگیری پرونده به درخواست مرجع")
        self.assertEqual(cancellation.previous_status, Letter.Status.REGISTERED)
        self.assertTrue(timezone.is_aware(cancellation.canceled_at))

        self.assertEqual(intake_delivery.status, Delivery.Status.CANCELED)
        self.assertEqual(court_delivery.status, Delivery.Status.CANCELED)

        for delivery in Delivery.objects.filter(letter = letter) :
            event = DeliveryEvent.objects.get(
                delivery = delivery,
                event_type = DeliveryEvent.Type.CANCELED,
            )

            self.assertEqual(
                event.metadata["previous_delivery_status"],
                previous_statuses[delivery.pk],
            )

            self.assertEqual(event.actor_id, self.secretary.pk)

        self.assertTrue(
            LetterCancellation.objects.filter(letter = letter).exists()
        )

        # A second cancellation must be rejected.
        with self.assertRaises(ValidationError) :
            cancel_registered_letter(
                letter_id = letter.pk,
                actor = self.secretary,
                reason = "ابطال مجدد",
            )

    def test_non_manager_cannot_cancel_registered_letter(self) :
        letter, _delivery = self._register_letter(
            number = "1405/CANCEL-002",
        )

        with self.assertRaises(ValidationError) :
            cancel_registered_letter(
                letter_id = letter.pk,
                actor = self.court_operator,
                reason = "تلاش کاربر غیرمجاز",
            )

        letter.refresh_from_db()

        self.assertEqual(letter.status, Letter.Status.REGISTERED)
        self.assertFalse(
            LetterCancellation.objects.filter(letter = letter).exists()
        )

    def test_draft_letter_cannot_be_canceled(self) :
        letter = self._create_draft_letter(
            subject = "پیش‌نویس غیرقابل ابطال",
        )

        with self.assertRaises(ValidationError) :
            cancel_registered_letter(
                letter_id = letter.pk,
                actor = self.secretary,
                reason = "تست ابطال پیش‌نویس",
            )

        letter.refresh_from_db()

        self.assertEqual(letter.status, Letter.Status.DRAFT)
        self.assertFalse(
            LetterCancellation.objects.filter(letter = letter).exists()
        )

    def test_create_draft_letter_for_active_employee(self) :
        letter = create_draft_letter(
            association_id = self.association.pk,
            actor = self.secretary,
            subject = "پیش‌نویس آزمایشی",
            sender_name = "مرجع آزمایشی",
        )
        self.assertEqual(letter.status, Letter.Status.DRAFT)
        self.assertEqual(letter.created_by_id, self.secretary.pk)
        self.assertEqual(letter.association_id, self.association.pk)

    def test_create_draft_letter_rejects_user_without_staff_membership(self) :
        ordinary_user = User.objects.create_user(
            username = "ordinary_workflow_user",
            password = "test-password",
        )
        with self.assertRaises(ValidationError) :
            create_draft_letter(
                association_id = self.association.pk,
                actor = ordinary_user,
                subject = "پیش‌نویس غیرمجاز",
            )

    def test_register_letter_creates_intake_delivery_and_audit_events(self) :
        draft = self._create_draft_letter()

        registered, delivery = register_letter(
            letter_id = draft.pk,
            actor = self.secretary,
            registration_number = "1405/100",
            intake_unit_id = self.secretariat.pk,
        )

        registered.refresh_from_db()
        self.assertEqual(registered.status, Letter.Status.REGISTERED)
        self.assertEqual(registered.registration_number, "1405/100")
        self.assertEqual(registered.registered_by_id, self.secretary.pk)
        self.assertIsNotNone(registered.registered_at)
        self.assertEqual(delivery.recipient_unit_id, self.secretariat.pk)
        self.assertEqual(delivery.status, Delivery.Status.RECEIVED)
        self.assertEqual(
            list(delivery.events.values_list("event_type", flat = True)),
            [
                DeliveryEvent.Type.CREATED,
                DeliveryEvent.Type.REGISTERED,
                DeliveryEvent.Type.RECEIVED,
            ],
        )

    def test_register_letter_rejects_another_employees_nonconfidential_draft(self) :
        other_staff = self._create_staff(
            username = "workflow_other_secretariat_staff",
            unit = self.secretariat,
        )
        draft = self._create_draft_letter(subject = "پیش‌نویس متعلق به کارمند دیگر")

        with self.assertRaises(ValidationError) as context :
            register_letter(
                letter_id = draft.pk,
                actor = other_staff,
                registration_number = "1405/OWNER-FAIL",
                intake_unit_id = self.secretariat.pk,
            )

        self.assertIn("فقط ایجادکننده پیش‌نویس مجاز به ثبت آن است.", " ".join(context.exception.messages))
        draft.refresh_from_db()
        self.assertEqual(draft.status, Letter.Status.DRAFT)
        self.assertEqual(draft.registration_number, "")
        self.assertFalse(Delivery.objects.filter(letter = draft).exists())

    def test_manager_cannot_register_another_employees_draft_when_confidentiality_is_disabled(self) :
        draft = Letter.objects.create(
            association = self.association,
            direction = Letter.Direction.INCOMING,
            status = Letter.Status.DRAFT,
            confidentiality = Letter.Confidentiality.CONFIDENTIAL,
            subject = "پیش‌نویس دارای برچسب محرمانگی قدیمی",
            sender_name = "مرجع قضایی آزمایشی",
            created_by = self.court_operator,
        )

        with self.assertRaises(ValidationError) as context :
            register_letter(
                letter_id = draft.pk,
                actor = self.secretary,
                registration_number = "1405/LEGACY-CONFIDENTIAL-MANAGER",
                intake_unit_id = self.secretariat.pk,
            )

        self.assertIn(
            "فقط ایجادکننده پیش‌نویس مجاز به ثبت آن است.",
            " ".join(context.exception.messages),
        )
        draft.refresh_from_db()
        self.assertEqual(draft.status, Letter.Status.DRAFT)
        self.assertEqual(draft.registration_number, "")
        self.assertFalse(Delivery.objects.filter(letter = draft).exists())

    def test_register_letter_rejects_non_draft_letter(self) :
        letter, _ = self._register_letter()

        with self.assertRaises(ValidationError) :
            register_letter(
                letter_id = letter.pk,
                actor = self.secretary,
                registration_number = "1405/101",
                intake_unit_id = self.secretariat.pk,
            )

    def test_register_letter_rejects_duplicate_registration_number(self) :
        self._register_letter(number = "1405/200")
        duplicate = self._create_draft_letter(subject = "نامه تکراری")

        with self.assertRaises(ValidationError) as context :
            register_letter(
                letter_id = duplicate.pk,
                actor = self.secretary,
                registration_number = "1405/200",
                intake_unit_id = self.secretariat.pk,
            )

        self.assertIn(
            "این شماره ثبت قبلاً برای نامه دیگری در همین کانون استفاده شده است.",
            " ".join(context.exception.messages),
        )
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.status, Letter.Status.DRAFT)

    def test_register_letter_rejects_equivalent_number_with_persian_digits_and_invisibles(self) :
        self._register_letter(number = "۱۴۰۵/۱۲۳۴")
        duplicate = self._create_draft_letter(subject = "شماره معادل")

        with self.assertRaises(ValidationError) as context :
            register_letter(
                letter_id = duplicate.pk,
                actor = self.secretary,
                registration_number = "1405 / 12‌34",
                intake_unit_id = self.secretariat.pk,
            )

        self.assertIn("شماره ثبت", " ".join(context.exception.messages))
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.status, Letter.Status.DRAFT)
        self.assertEqual(duplicate.registration_number, "")

    def test_register_letter_requires_actor_assignment_to_intake_unit(self) :
        draft = self._create_draft_letter()

        with self.assertRaises(ValidationError) :
            register_letter(
                letter_id = draft.pk,
                actor = self.court_operator,
                registration_number = "1405/201",
                intake_unit_id = self.secretariat.pk,
            )

    def test_route_delivery_to_unit_creates_child_and_forward_event(self) :
        _, intake_delivery, court_delivery = self._route_to_court()

        intake_delivery.refresh_from_db()
        self.assertEqual(intake_delivery.status, Delivery.Status.FORWARDED)
        self.assertEqual(court_delivery.parent_delivery_id, intake_delivery.pk)
        self.assertEqual(court_delivery.recipient_unit_id, self.court.pk)
        self.assertEqual(court_delivery.status, Delivery.Status.PENDING)
        self.assertTrue(
            intake_delivery.events.filter(
                event_type = DeliveryEvent.Type.FORWARDED,
            ).exists()
        )

    def test_route_delivery_rejects_actor_outside_source_unit(self) :
        _, intake_delivery = self._register_letter()

        with self.assertRaises(ValidationError) :
            route_delivery_to_unit(
                delivery_id = intake_delivery.pk,
                recipient_unit_id = self.court.pk,
                actor = self.court_operator,
            )

    def test_route_delivery_rejects_unit_from_another_association(self) :
        _, intake_delivery = self._register_letter()

        with self.assertRaises(ValidationError) :
            route_delivery_to_unit(
                delivery_id = intake_delivery.pk,
                recipient_unit_id = self.other_unit.pk,
                actor = self.secretary,
            )

    def test_route_delivery_rejects_duplicate_child_recipient(self) :
        _, intake_delivery, _ = self._route_to_court()

        with self.assertRaises(ValidationError) :
            route_delivery_to_unit(
                delivery_id = intake_delivery.pk,
                recipient_unit_id = self.court.pk,
                actor = self.secretary,
            )

    def test_assign_delivery_to_employee_creates_personal_delivery(self) :
        _, _, court_delivery = self._route_to_court()

        personal_delivery = assign_delivery_to_employee(
            delivery_id = court_delivery.pk,
            recipient_user_id = self.court_employee.pk,
            actor = self.court_operator,
        )

        self.assertEqual(personal_delivery.recipient_user_id, self.court_employee.pk)
        self.assertEqual(personal_delivery.parent_delivery_id, court_delivery.pk)
        self.assertTrue(
            personal_delivery.events.filter(
                event_type = DeliveryEvent.Type.ASSIGNED,
            ).exists()
        )

    def test_assign_delivery_rejects_employee_not_assigned_to_unit(self) :
        _, _, court_delivery = self._route_to_court()

        with self.assertRaises(ValidationError) :
            assign_delivery_to_employee(
                delivery_id = court_delivery.pk,
                recipient_user_id = self.secretary.pk,
                actor = self.court_operator,
            )

    def test_assign_delivery_rejects_actor_outside_recipient_unit(self) :
        _, _, court_delivery = self._route_to_court()

        with self.assertRaises(ValidationError) :
            assign_delivery_to_employee(
                delivery_id = court_delivery.pk,
                recipient_user_id = self.court_employee.pk,
                actor = self.secretary,
            )

    def test_mark_received_changes_pending_delivery(self) :
        _, _, court_delivery = self._route_to_court()

        result = mark_delivery_received(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
        )

        self.assertEqual(result.status, Delivery.Status.RECEIVED)
        self.assertIsNotNone(result.received_at)
        self.assertTrue(
            result.events.filter(event_type = DeliveryEvent.Type.RECEIVED).exists()
        )

    def test_mark_viewed_records_receipt_and_view_when_pending(self) :
        _, _, court_delivery = self._route_to_court()

        result = mark_delivery_viewed(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
        )

        self.assertEqual(result.status, Delivery.Status.READ)
        self.assertIsNotNone(result.received_at)
        self.assertIsNotNone(result.read_at)
        self.assertTrue(
            result.events.filter(event_type = DeliveryEvent.Type.RECEIVED).exists()
        )
        self.assertTrue(
            result.events.filter(event_type = DeliveryEvent.Type.VIEWED).exists()
        )

    def test_personal_delivery_can_only_be_viewed_by_named_recipient(self) :
        _, _, court_delivery = self._route_to_court()
        personal_delivery = assign_delivery_to_employee(
            delivery_id = court_delivery.pk,
            recipient_user_id = self.court_employee.pk,
            actor = self.court_operator,
        )

        with self.assertRaises(ValidationError) :
            mark_delivery_viewed(
                delivery_id = personal_delivery.pk,
                actor = self.court_operator,
            )

        result = mark_delivery_viewed(
            delivery_id = personal_delivery.pk,
            actor = self.court_employee,
        )
        self.assertEqual(result.status, Delivery.Status.READ)

    def test_forwarded_parent_cannot_be_marked_viewed_again(self) :
        _letter, intake_delivery = self._register_letter(number = "1405/FORWARDED-VIEW")
        route_delivery_to_unit(
            delivery_id = intake_delivery.pk,
            recipient_unit_id = self.court.pk,
            actor = self.secretary,
        )

        with self.assertRaises(ValidationError) :
            mark_delivery_viewed(
                delivery_id = intake_delivery.pk,
                actor = self.secretary,
            )

    def test_start_and_complete_delivery_work(self) :
        _, _, court_delivery = self._route_to_court()
        mark_delivery_received(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
        )

        in_progress = start_delivery_work(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
            description = "بررسی اولیه",
        )
        self.assertEqual(in_progress.status, Delivery.Status.IN_PROGRESS)
        self.assertTrue(
            in_progress.events.filter(
                event_type = DeliveryEvent.Type.IN_PROGRESS,
            ).exists()
        )

        completed = complete_delivery(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
            description = "اقدام انجام شد",
        )
        self.assertEqual(completed.status, Delivery.Status.COMPLETED)
        self.assertIsNotNone(completed.completed_at)

    def test_completed_delivery_cannot_be_returned(self) :
        _, _, court_delivery = self._route_to_court()
        mark_delivery_received(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
        )
        complete_delivery(
            delivery_id = court_delivery.pk,
            actor = self.court_operator,
        )

        with self.assertRaises(ValidationError) :
            return_delivery(
                delivery_id = court_delivery.pk,
                actor = self.court_operator,
                reason = "عودت آزمایشی",
            )

    def test_return_requires_reason(self) :
        _, _, court_delivery = self._route_to_court()

        with self.assertRaises(ValidationError) :
            return_delivery(
                delivery_id = court_delivery.pk,
                actor = self.court_operator,
                reason = "   ",
            )

    def test_record_attachment_download_rejects_attachment_from_other_letter(self) :
        letter, _, court_delivery = self._route_to_court()
        other_letter = self._create_draft_letter(subject = "نامه دیگر")
        attachment = LetterAttachment.objects.create(
            letter = other_letter,
            file = "letters/test/other.pdf",
            original_name = "other.pdf",
            uploaded_by = self.secretary,
        )

        with self.assertRaises(ValidationError) :
            record_attachment_download(
                delivery_id = court_delivery.pk,
                attachment_id = attachment.pk,
                actor = self.court_operator,
            )

    def test_record_attachment_download_creates_audit_event(self) :
        letter, _, court_delivery = self._route_to_court()
        attachment = LetterAttachment.objects.create(
            letter = letter,
            file = "letters/test/notice.pdf",
            original_name = "notice.pdf",
            uploaded_by = self.secretary,
        )

        result = record_attachment_download(
            delivery_id = court_delivery.pk,
            attachment_id = attachment.pk,
            actor = self.court_operator,
            ip_address = "192.0.2.10",
            user_agent = "Workflow test",
        )

        self.assertEqual(result.pk, attachment.pk)
        event = court_delivery.events.get(
            event_type = DeliveryEvent.Type.ATTACHMENT_DOWNLOADED
        )
        self.assertEqual(event.actor_id, self.court_operator.pk)
        self.assertEqual(event.metadata["attachment_id"], attachment.pk)

    def test_regular_staff_in_source_unit_cannot_route(self) :
        regular_secretariat_staff = self._create_staff(
            username = "workflow_regular_secretary",
            unit = self.secretariat,
        )
        _letter, intake_delivery = self._register_letter(number = "1405/REGULAR-ROUTE")

        with self.assertRaises(ValidationError) :
            route_delivery_to_unit(
                delivery_id = intake_delivery.pk,
                recipient_unit_id = self.court.pk,
                actor = regular_secretariat_staff,
            )

    def test_regular_staff_in_destination_unit_cannot_assign(self) :
        regular_court_staff = self._create_staff(
            username = "workflow_regular_court_staff",
            unit = self.court,
        )
        _letter, _intake_delivery, court_delivery = self._route_to_court(
            number = "1405/REGULAR-ASSIGN"
        )

        with self.assertRaises(ValidationError) :
            assign_delivery_to_employee(
                delivery_id = court_delivery.pk,
                recipient_user_id = self.court_employee.pk,
                actor = regular_court_staff,
            )

    def test_confidential_letter_registration_requires_unit_manager(self) :
        regular_secretariat_staff = self._create_staff(
            username = "workflow_confidential_regular",
            unit = self.secretariat,
        )
        draft = create_draft_letter(
            association_id = self.association.pk,
            actor = self.secretary,
            subject = "پیش‌نویس محرمانه",
            sender_name = "مرجع آزمایشی",
            confidentiality = Letter.Confidentiality.CONFIDENTIAL,
        )

        with self.assertRaises(ValidationError) :
            register_letter(
                letter_id = draft.pk,
                actor = regular_secretariat_staff,
                registration_number = "1405/CONF-REG",
                intake_unit_id = self.secretariat.pk,
            )

    def test_regular_staff_cannot_create_confidential_incoming_letter(self) :
        with self.assertRaises(ValidationError) :
            create_draft_letter(
                association_id = self.association.pk,
                actor = self.court_employee,
                subject = "نامه محرمانه آزمایشی",
                direction = Letter.Direction.INCOMING,
                sender_name = "مرجع آزمایشی",
                confidentiality = Letter.Confidentiality.CONFIDENTIAL,
            )

    def test_secretariat_manager_can_create_confidential_incoming_letter(self) :
        letter = create_draft_letter(
            association_id = self.association.pk,
            actor = self.secretary,
            subject = "نامه محرمانه وارده",
            direction = Letter.Direction.INCOMING,
            sender_name = "مرجع آزمایشی",
            confidentiality = Letter.Confidentiality.CONFIDENTIAL,
        )

        self.assertEqual(
            letter.confidentiality,
            Letter.Confidentiality.CONFIDENTIAL,
        )

    # def test_origin_unit_manager_can_create_confidential_outgoing_letter(self) :
    #     letter = create_draft_letter(
    #         association_id = self.association.pk,
    #         actor = self.court_manager,
    #         subject = "نامه محرمانه صادره",
    #         direction = Letter.Direction.OUTGOING,
    #         origin_unit_id = self.court.pk,
    #         confidentiality = Letter.Confidentiality.CONFIDENTIAL,
    #     )
    #
    #     self.assertEqual(
    #         letter.confidentiality,
    #         Letter.Confidentiality.CONFIDENTIAL,
    #     )

    # def test_regular_staff_cannot_enable_legacy_confidentiality_for_new_letter(self):
    #     letter = create_draft_letter(
    #         association_id=self.association.pk,
    #         actor=self.court_employee,
    #         subject="نامه جدید با درخواست محرمانگی قدیمی",
    #         sender_name="مرجع آزمایشی",
    #         confidentiality=Letter.Confidentiality.CONFIDENTIAL,
    #     )
    #
    #     self.assertEqual(letter.confidentiality, Letter.Confidentiality.UNIT)
    #
    # def test_secretariat_manager_cannot_enable_confidentiality_for_new_letter(self):
    #     letter = create_draft_letter(
    #         association_id=self.association.pk,
    #         actor=self.secretary,
    #         subject="نامه جدید دبیرخانه با درخواست محرمانگی قدیمی",
    #         sender_name="مرجع آزمایشی",
    #         confidentiality=Letter.Confidentiality.CONFIDENTIAL,
    #     )
    #
    #     self.assertEqual(letter.confidentiality, Letter.Confidentiality.UNIT)
