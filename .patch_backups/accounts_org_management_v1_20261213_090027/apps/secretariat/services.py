"""Transactional services for the secretariat letter workflow.

These functions are the only supported write path for registration,
routing and recipient status changes. Views should call these services
rather than updating Letter/Delivery fields directly.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.organizations.permissions import has_active_unit_role

from .models import (
    Delivery,
    DeliveryEvent,
    Letter,
    LetterAttachment,
    LetterCancellation,
)
from .rich_text import rich_html_has_text, sanitize_rich_html
from .file_validation import validate_uploaded_attachment
from .normalization import (
    clean_registration_number_display,
    normalize_registration_number,
)

import hashlib

from django.conf import settings
import re
import jdatetime
from django.db import transaction
from django.db.models import Q
from apps.organizations.models import Association
from .models import LetterRegistryCounter
from .normalization import normalize_registration_number
from .confidentiality import (
    can_view_confidential_delivery_content,
    require_letter_confidentiality_authority,
)

# SECRETARIAT_AUTO_REGISTRY_V4_HELPERS
_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _jalali_year_date_range(year):
    start = jdatetime.date(year, 1, 1).togregorian()
    end = jdatetime.date(year + 1, 1, 1).togregorian()
    return start, end


def _initial_registry_counter_value(*, association_id, direction, jalali_year, start_date, end_date):
    """Seed the first automatic sequence from recognizable legacy numbers in this year."""
    legacy_numbers = Letter.objects.filter(
        association_id=association_id,
        direction=direction,
        registered_at__gte=start_date,
        registered_at__lt=end_date,
    ).exclude(registration_number="").values_list("registration_number", flat=True)
    maximum = 0
    year_prefix = str(jalali_year)
    for raw_value in legacy_numbers:
        value = str(raw_value or "").strip().translate(_PERSIAN_DIGITS)
        match = re.fullmatch(rf"{re.escape(year_prefix)}[-/](\d{{1,10}})", value)
        if match is None:
            match = re.fullmatch(r"(\d{1,10})", value)
        if match:
            maximum = max(maximum, int(match.group(1)))
    return maximum


def _next_registration_number(*, association_id, direction, registered_at=None):
    """Allocate a collision-safe Jalali-year number under an association row lock."""
    allowed_directions = {value for value, _label in Letter.Direction.choices}
    if direction not in allowed_directions:
        raise ValidationError("نوع دفتر برای تولید شماره ثبت معتبر نیست.")

    local_date = timezone.localdate(registered_at) if registered_at is not None else timezone.localdate()
    jalali_year = jdatetime.date.fromgregorian(date=local_date).year
    start_date, end_date = _jalali_year_date_range(jalali_year)

    # Lock the existing association row first. This also serializes creation of
    # the first counter row, when SELECT FOR UPDATE on a missing counter is ineffective.
    with transaction.atomic():
        Association.objects.select_for_update().get(pk=association_id)
        counter = LetterRegistryCounter.objects.filter(
            association_id=association_id,
            direction=direction,
            jalali_year=jalali_year,
        ).first()
        if counter is None:
            initial_value = _initial_registry_counter_value(
                association_id=association_id,
                direction=direction,
                jalali_year=jalali_year,
                start_date=start_date,
                end_date=end_date,
            )
            counter = LetterRegistryCounter.objects.create(
                association_id=association_id,
                direction=direction,
                jalali_year=jalali_year,
                last_number=initial_value,
            )
        counter = LetterRegistryCounter.objects.select_for_update().get(pk=counter.pk)

        while True:
            counter.last_number += 1
            candidate = f"{jalali_year}-{counter.last_number:05d}"
            normalized = normalize_registration_number(candidate)
            exists = Letter.objects.filter(
                association_id=association_id,
                direction=direction,
            ).filter(
                Q(registration_number=candidate)
                | Q(registration_number_normalized=normalized)
            ).exists()
            if not exists:
                break

        counter.save(update_fields=("last_number", "updated_at"))
        return candidate


TERMINAL_DELIVERY_STATUSES = {
    Delivery.Status.COMPLETED,
    Delivery.Status.RETURNED,
    Delivery.Status.CANCELED,
}
ROUTABLE_DELIVERY_STATUSES = {
    Delivery.Status.PENDING,
    Delivery.Status.RECEIVED,
    Delivery.Status.READ,
    Delivery.Status.IN_PROGRESS,
    Delivery.Status.FORWARDED,
}


def _require_unit_manager_assignment(*, user, unit):
    """Require an active UnitAssignment explicitly marked as unit manager."""
    if not has_active_unit_role(user, unit, UnitAssignment.Role.UNIT_MANAGER):
        raise ValidationError("فقط مسئول تعیین‌شده همین واحد مجاز به ارجاع یا تخصیص نامه است.")


def _require_active_staff_assignment(*, user, unit, allow_association_manager=True):
    """Return the active membership for a user assigned to ``unit``."""
    if user is None or not getattr(user, "is_active", False):
        raise ValidationError("حساب کاربری فعال نیست.")

    if not unit.is_active or not unit.association.is_active:
        raise ValidationError("واحد یا کانون انتخاب‌شده فعال نیست.")

    ancestor = unit.parent
    visited_units = {unit.pk}
    while ancestor is not None:
        if ancestor.pk in visited_units:
            raise ValidationError("ساختار واحدهای سازمانی دارای چرخه است.")
        visited_units.add(ancestor.pk)
        if not ancestor.is_active or ancestor.association_id != unit.association_id:
            raise ValidationError("ساختار بالادستی این واحد معتبر یا فعال نیست.")
        ancestor = ancestor.parent

    membership = StaffMembership.objects.select_for_update().filter(
        user_id=user.pk,
        association_id=unit.association_id,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
    ).first()
    if membership is None:
        raise ValidationError("کاربر همکاری فعال با این کانون ندارد.")

    if allow_association_manager:
        from apps.organizations.permissions import has_association_wide_management_access
        if has_association_wide_management_access(user, unit.association_id):
            return membership

    assignment = UnitAssignment.objects.select_for_update().filter(
        membership=membership,
        unit=unit,
        is_active=True,
        ended_at__isnull=True,
    ).first()
    if assignment is None:
        raise ValidationError("کاربر به‌صورت فعال به این واحد منتسب نیست.")

    return membership


def _validate_active_unit(unit):
    if not unit.is_active or not unit.association.is_active:
        raise ValidationError("واحد یا کانون مقصد غیرفعال است.")

    ancestor = unit.parent
    visited = {unit.pk}
    while ancestor is not None:
        if ancestor.pk in visited:
            raise ValidationError("ساختار واحدهای سازمانی دارای چرخه است.")
        visited.add(ancestor.pk)
        if not ancestor.is_active:
            raise ValidationError("یکی از واحدهای بالادستی غیرفعال است.")
        ancestor = ancestor.parent
    return unit


def _get_active_units(unit_ids):
    """Lock multiple units in stable PK order without serializing the whole association."""
    ids = sorted({int(unit_id) for unit_id in unit_ids if unit_id is not None})
    if not ids:
        return {}

    units = list(
        OrganizationalUnit.objects.select_for_update(of=("self",))
        .select_related("association", "parent")
        .filter(pk__in=ids)
        .order_by("pk")
    )
    by_id = {unit.pk: unit for unit in units}
    if len(by_id) != len(ids):
        raise ValidationError("یکی از واحدهای سازمانی انتخاب‌شده پیدا نشد.")
    for unit in units:
        _validate_active_unit(unit)
    return by_id


def _get_active_unit(unit_id):
    """Lock one unit row; association-level mutations use their own aggregate lock."""
    try:
        return _get_active_units((unit_id,))[int(unit_id)]
    except (TypeError, ValueError) as exc:
        raise ValidationError("شناسه واحد سازمانی معتبر نیست.") from exc


def _get_locked_delivery(delivery_id):
    """Lock only this letter's aggregate: Letter -> WorkflowRun -> Delivery."""
    try:
        letter_id = Delivery.objects.only("letter_id").get(pk=delivery_id).letter_id
    except Delivery.DoesNotExist as exc:
        raise ValidationError("ارجاع موردنظر پیدا نشد.") from exc

    # The Letter row is the serialization point shared by registration,
    # workflow creation, cancellation and legacy delivery mutations. Avoid an
    # Association-wide lock here so unrelated letters can progress in parallel.
    try:
        Letter.objects.select_for_update(of=("self",)).only("pk").get(pk=letter_id)
    except Letter.DoesNotExist as exc:
        raise ValidationError("نامه مرتبط با این ارجاع پیدا نشد.") from exc

    from .workflow_models import WorkflowRun

    # One live run is the invariant, but lock all if legacy/corrupt data violates it.
    list(
        WorkflowRun.objects.select_for_update(of=("self",))
        .filter(
            letter_id=letter_id,
            status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )

    try:
        return Delivery.objects.select_for_update(of=("self",)).select_related(
            "letter",
            "recipient_unit__association",
            "recipient_user",
            "parent_delivery__recipient_unit",
            "parent_delivery__recipient_user",
        ).get(pk=delivery_id)
    except Delivery.DoesNotExist as exc:
        raise ValidationError("ارجاع موردنظر پیدا نشد.") from exc



def _get_delivery_unit(delivery):
    """Find the nearest unit in the delivery's ancestry.

    A user-level delivery is always expected to descend from a unit-level
    delivery. This preserves the organizational context for later access
    checks even when a notice has been assigned to an individual.
    """
    current = delivery
    visited = set()

    while current is not None:
        if current.pk in visited:
            raise ValidationError("زنجیره ارجاع دارای چرخه است.")
        visited.add(current.pk)

        if current.recipient_unit_id:
            return current.recipient_unit
        current = current.parent_delivery

    raise ValidationError("واحد مبنای این ارجاع مشخص نیست.")


def _ensure_delivery_is_open(delivery):
    if delivery.letter.status == Letter.Status.ARCHIVED:
        raise ValidationError(
            "نامه بایگانی نهایی شده است؛ برای ادامه کار ابتدا باید با مجوز از بایگانی بازگشایی شود."
        )
    if delivery.letter.status == Letter.Status.CANCELED:
        raise ValidationError(
            "این نامه باطل شده و امکان ارجاع یا تخصیص مجدد آن وجود ندارد."
        )

    if delivery.status not in ROUTABLE_DELIVERY_STATUSES:
        raise ValidationError(
            "این ارجاع در وضعیت فعلی قابل ادامه نیست."
        )


def _ensure_letter_not_archived_for_action(delivery):
    if delivery.letter.status == Letter.Status.ARCHIVED:
        raise ValidationError(
            "نامه بایگانی نهایی شده است؛ ابتدا باید با مجوز از بایگانی بازگشایی شود."
        )


def _authorize_delivery_recipient(*, delivery, actor):
    """Authorize legacy delivery actions or the exact active workflow assignee.

    Once a letter has an active workflow, membership in the delivery's unit
    is not enough. Only the actor authorized for the current stage and exact
    current delivery may perform receipt/view/status operations. This is the
    central guard used by the legacy service entry points.
    """
    from .workflow_services import can_user_act_on_workflow_delivery

    workflow_access = can_user_act_on_workflow_delivery(
        delivery=delivery,
        actor=actor,
    )
    if workflow_access is not None:
        if workflow_access is not True:
            raise ValidationError(
                "این ارجاع تحت کنترل گردش کار است؛ فقط مسئول مجاز مرحله جاری می‌تواند اقدام کند."
            )
        if not can_view_confidential_delivery_content(
            actor=actor,
            delivery=delivery,
        ):
            raise ValidationError(
                "مجوز مشاهده یا اقدام روی محتوای این نامه محرمانه را ندارید."
            )
        return _get_delivery_unit(delivery)

    if (
        delivery.parent_delivery_id is not None
        and delivery.assigned_by_id == actor.pk
    ):
        raise ValidationError(
            "ارجاع صادرشده توسط شما فقط برای پیگیری قابل مشاهده است."
        )
    unit = _get_delivery_unit(delivery)

    if delivery.recipient_user_id and delivery.recipient_user_id != actor.pk:
        raise ValidationError("این ابلاغیه به حساب کاربری شما تحویل نشده است.")
    if not can_view_confidential_delivery_content(actor=actor, delivery=delivery):
        raise ValidationError(
            "مجوز مشاهده یا اقدام روی محتوای این نامه محرمانه را ندارید."
        )
    _require_active_staff_assignment(user=actor, unit=unit)
    return unit


def _authorize_delivery_content_access(*, delivery, actor):
    """Authorize content access under the same recipient/workflow policy.

    Confidential letters are checked by the dedicated confidentiality policy.
    Ordinary letters still require the actual recipient or current workflow
    assignee. There is no secondary fallback path that can bypass that check.
    """
    if actor is None or not getattr(actor, "is_active", False):
        raise ValidationError("حساب کاربری فعال نیست.")

    if delivery.letter.confidentiality == Letter.Confidentiality.CONFIDENTIAL:
        if not can_view_confidential_delivery_content(
            actor=actor,
            delivery=delivery,
        ):
            raise ValidationError(
                "شما مجاز به مشاهده محتوای این نامه محرمانه نیستید."
            )
        return

    _authorize_delivery_recipient(delivery=delivery, actor=actor)


def _record_event(
    *,
    delivery,
    event_type,
    actor,
    description="",
    ip_address=None,
    user_agent="",
    metadata=None,
):
    event = DeliveryEvent(
        delivery=delivery,
        event_type=event_type,
        actor=actor,
        description=description,
        ip_address=ip_address,
        user_agent=(user_agent or "")[:500],
        metadata=metadata or {},
    )
    event.full_clean()
    event.save()
    return event


@transaction.atomic
def create_draft_letter(
    *,
    association_id,
    actor,
    subject,
    direction=Letter.Direction.INCOMING,
    priority=Letter.Priority.NORMAL,
    body="",
    sender_name="",
    sender_reference_number="",
    sender_date=None,
    origin_unit_id=None,
    recipient_name="",
    recipient_organization="",
    recipient_department="",
    recipient_address="",
    recipient_title="",
    issue_date=None,
    beneficiary_name="",
    beneficiary_license_number="",
    signatory_name="",
    signatory_title="",
    registry_note="",
    previous_letter_direction=None,
    previous_letter_id=None,
    confidentiality=Letter.Confidentiality.UNIT,
):
    """Create a draft letter for an active employee of the association."""
    association = Association.objects.select_for_update().get(pk=association_id)
    if not association.is_active:
        raise ValidationError("امکان ایجاد نامه در کانون غیرفعال وجود ندارد.")
    if actor is None or not getattr(actor, "is_active", False):
        raise ValidationError("حساب کاربری فعال نیست.")

    # LETTER_CREATE_HISTORY_UI_V3_SERVICE
    previous_letter = None
    if previous_letter_id not in (None, ""):
        try:
            previous_association_id = Letter.objects.filter(
                pk=previous_letter_id
            ).values_list("association_id", flat=True).first()
            if previous_association_id is None:
                raise Letter.DoesNotExist
            # Reject cross-association links before waiting on a foreign Letter
            # lock. Otherwise two invalid cross-association submissions could
            # each hold their own Association/Letter and deadlock on the other.
            if previous_association_id != association.pk:
                raise ValidationError("نامه سابقه باید متعلق به همین کانون باشد.")
            previous_letter = Letter.objects.select_for_update(of=("self",)).get(
                pk=previous_letter_id,
                association_id=association.pk,
            )
        except (Letter.DoesNotExist, TypeError, ValueError) as exc:
            raise ValidationError("نامه سابقه انتخاب‌شده پیدا نشد.") from exc
        if previous_letter.direction not in (Letter.Direction.INCOMING, Letter.Direction.OUTGOING):
            raise ValidationError("سابقه باید از دفتر وارده یا صادره انتخاب شود.")
        if previous_letter_direction and previous_letter.direction != previous_letter_direction:
            raise ValidationError("دفتر انتخاب‌شده با نوع نامه سابقه مطابقت ندارد.")
        if (
            previous_letter.status not in (Letter.Status.REGISTERED, Letter.Status.ARCHIVED)
            or previous_letter.registered_at is None
            or not previous_letter.registration_number
        ):
            raise ValidationError("فقط نامه ثبت‌شده یا بایگانی‌شده می‌تواند سابقه باشد.")
        from .letter_registry_views import _visible_registered_letters
        if not _visible_registered_letters(actor, previous_letter.direction).filter(
            association_id=association.pk,
            pk=previous_letter.pk,
            status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED),
        ).exists():
            raise ValidationError("نامه سابقه در محدوده دسترسی شما نیست.")

    # Lock organizational unit before staff membership/assignment rows. This
    # matches delivery routing and appointment administration lock order.
    origin_unit = _get_active_unit(origin_unit_id) if origin_unit_id is not None else None
    if origin_unit is not None:
        if origin_unit.association_id != association.pk:
            raise ValidationError("واحد صادرکننده متعلق به کانون انتخاب‌شده نیست.")

    membership = StaffMembership.objects.select_for_update(of=("self",)).filter(
        user_id=actor.pk,
        association=association,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
    ).first()
    if membership is None:
        raise ValidationError("کاربر همکاری فعال با این کانون ندارد.")

    if origin_unit is not None:
        _require_active_staff_assignment(user=actor, unit=origin_unit)

    if confidentiality == Letter.Confidentiality.CONFIDENTIAL :
        origin_unit = None

        if origin_unit_id :
            origin_unit = OrganizationalUnit.objects.filter(
                pk = origin_unit_id,
                association_id = association.pk,
                is_active = True,
            ).first()

        require_letter_confidentiality_authority(
            actor = actor,
            association_id = association.pk,
            direction = direction,
            origin_unit = origin_unit,
        )

    clean_body = sanitize_rich_html(body or "")
    letter = Letter(
        association=association,
        direction=direction,
        status=Letter.Status.DRAFT,
        priority=priority,
        confidentiality=confidentiality,
        subject=subject,
        body=clean_body,
        sender_name=sender_name,
        sender_reference_number=sender_reference_number,
        sender_date=sender_date,
        origin_unit=origin_unit,
        recipient_name=(recipient_name or "").strip(),
        recipient_organization=(recipient_organization or "").strip(),
        recipient_department=(recipient_department or "").strip(),
        recipient_address=(recipient_address or "").strip(),
        recipient_title=(recipient_title or "").strip(),
        issue_date=issue_date,
        beneficiary_name=(beneficiary_name or "").strip(),
        beneficiary_license_number=(beneficiary_license_number or "").strip(),
        signatory_name=(signatory_name or "").strip(),
        signatory_title=(signatory_title or "").strip(),
        registry_note=(registry_note or "").strip(),
        previous_letter=previous_letter,
        created_by=actor,
    )
    letter.full_clean()
    letter.save()
    return letter


@transaction.atomic
def update_letter_content(
    *,
    delivery_id,
    actor,
    subject,
    body,
    ip_address=None,
    user_agent="",
):
    """Update the original letter text only while it is still at Secretariat.

    The initial Secretariat delivery is the single editable stage. As soon as
    it is routed to another unit or sent to a member, the shared Letter body is
    frozen so that downstream recipients never see a silently changed notice.
    """
    delivery = _get_locked_delivery(delivery_id)

    # Only the original delivery can be edited.
    if delivery.parent_delivery_id is not None or not delivery.recipient_unit_id:
        raise ValidationError(
            "ویرایش متن فقط از کارتابل اصلی دبیرخانه امکان‌پذیر است."
        )

    # Resolve the actual organizational unit.
    unit = delivery.recipient_unit

    if unit is None or unit.code.casefold() != "secretariat":
        raise ValidationError(
            "ویرایش متن نامه فقط در واحد دبیرخانه مجاز است."
        )

    # Editing requires an active assignment to this delivery.
    # Workflow-only content access is not sufficient for editing.
    _authorize_delivery_recipient(
        delivery=delivery,
        actor=actor,
    )

    if delivery.status not in (
        Delivery.Status.PENDING,
        Delivery.Status.RECEIVED,
        Delivery.Status.READ,
        Delivery.Status.IN_PROGRESS,
    ):
        raise ValidationError(
            "این نامه در وضعیت فعلی قابل ویرایش نیست."
        )

    if delivery.letter.status != Letter.Status.REGISTERED:
        raise ValidationError(
            "فقط نامه ثبت‌شده در دبیرخانه قابل ویرایش است."
        )

    if delivery.child_deliveries.exists():
        raise ValidationError(
            "پس از ارجاع نامه یا ارسال آن به وکیل، ویرایش متن مجاز نیست."
        )

    letter = Letter.objects.select_for_update().get(
        pk=delivery.letter_id
    )
    from .online_request_models import OnlineRequest

    if OnlineRequest.objects.filter(
            registered_letter_id = letter.pk
    ).exists() :
        raise ValidationError(
            "موضوع و متن نامه‌های ایجادشده از درخواست آنلاین وکیل قابل ویرایش نیست."
        )

    if letter.status != Letter.Status.REGISTERED:
        raise ValidationError(
            "فقط نامه ثبت‌شده در دبیرخانه قابل ویرایش است."
        )

    clean_subject = (subject or "").strip()

    if not clean_subject:
        raise ValidationError({
            "subject": "موضوع نامه الزامی است."
        })

    if len(clean_subject) > 300:
        raise ValidationError({
            "subject": "موضوع نامه نباید بیش از ۳۰۰ نویسه باشد."
        })

    raw_body = body or ""

    max_body_length = int(
        getattr(
            settings,
            "SECRETARIAT_MAX_LETTER_BODY_LENGTH",
            50_000,
        )
    )

    if len(raw_body) > max_body_length:
        raise ValidationError({
            "body": "متن نامه بیش از حد مجاز است."
        })

    clean_body = sanitize_rich_html(raw_body)

    if len(clean_body) > max_body_length * 6:
        raise ValidationError({
            "body": "متن نامه بیش از حد مجاز است."
        })

    if not clean_body or not rich_html_has_text(clean_body):
        raise ValidationError({
            "body": "متن نامه را وارد کنید."
        })

    old_subject = letter.subject
    old_body = letter.body or ""

    subject_changed = old_subject != clean_subject
    body_changed = old_body != clean_body

    if not subject_changed and not body_changed:
        raise ValidationError(
            "تغییری برای ذخیره وجود ندارد."
        )

    letter.subject = clean_subject
    letter.body = clean_body

    letter.save(
        update_fields=(
            "subject",
            "body",
            "updated_at",
        )
    )

    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.CONTENT_UPDATED,
        actor=actor,
        description="موضوع یا متن نامه در کارتابل دبیرخانه ویرایش شد.",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={
            "subject_changed": subject_changed,
            "body_changed": body_changed,
            "previous_body_sha256": hashlib.sha256(
                old_body.encode("utf-8")
            ).hexdigest(),
            "current_body_sha256": hashlib.sha256(
                clean_body.encode("utf-8")
            ).hexdigest(),
        },
    )

    return letter


@transaction.atomic
def register_letter(
    *,
    letter_id,
    actor,
    registration_number,
    intake_unit_id,
    previous_letter_direction=None,
    previous_letter_id=None,
    ip_address=None,
    user_agent="",
):
    """Register a draft letter and place it in the secretariat intake unit."""
    association_id = Letter.objects.only("association_id").get(
        pk=letter_id
    ).association_id
    Association.objects.select_for_update().get(pk=association_id)
    letter = Letter.objects.select_for_update(
        of=("self",)
    ).select_related("association", "origin_unit").get(pk=letter_id)

    if letter.status != Letter.Status.DRAFT:
        raise ValidationError("فقط نامه پیش‌نویس قابل ثبت در دبیرخانه است.")

    if not letter.association.is_active:
        raise ValidationError("کانون غیرفعال است.")


    number = str(registration_number or "").strip()
    if not number:
        number = _next_registration_number(
            association_id=letter.association_id,
            direction=letter.direction,
        )
    normalized_number = normalize_registration_number(number)
    if not normalized_number:
        raise ValidationError({"registration_number": "شماره ثبت الزامی است."})
    if len(number) > 50 or len(normalized_number) > 50:
        raise ValidationError({"registration_number": "شماره ثبت نباید بیش از ۵۰ نویسه باشد."})

    duplicate_number = Letter.objects.filter(
        association_id=letter.association_id,
        registration_number_normalized=normalized_number,
        direction=letter.direction,
    ).exclude(pk=letter.pk).exists()
    if duplicate_number:
        raise ValidationError({
            "registration_number": (
                "این شماره ثبت قبلاً برای نامه دیگری در همین کانون استفاده شده است."
            )
        })


    previous_letter = None
    if previous_letter_id is not None:
        previous_association_id = Letter.objects.filter(
            pk=previous_letter_id
        ).values_list("association_id", flat=True).first()
        if previous_association_id is None:
            raise ValidationError("نامه سابقه انتخاب‌شده پیدا نشد.")
        # Do not lock another association's letter while holding this letter.
        if previous_association_id != letter.association_id:
            raise ValidationError("نامه سابقه باید متعلق به همین کانون باشد.")
        previous_letter = Letter.objects.select_for_update(of=("self",)).filter(
            pk=previous_letter_id,
            association_id=letter.association_id,
        ).first()
        if previous_letter is None:
            raise ValidationError("نامه سابقه انتخاب‌شده پیدا نشد.")
        if previous_letter.direction not in (Letter.Direction.INCOMING, Letter.Direction.OUTGOING):
            raise ValidationError("سابقه باید از دفتر وارده یا صادره باشد.")
        if previous_letter_direction and previous_letter.direction != previous_letter_direction:
            raise ValidationError("نوع دفتر انتخاب‌شده با نامه سابقه مطابقت ندارد.")
        if (
            previous_letter.status not in (Letter.Status.REGISTERED, Letter.Status.ARCHIVED)
            or previous_letter.registered_at is None
            or not previous_letter.registration_number
        ):
            raise ValidationError("فقط نامه ثبت‌شده یا بایگانی‌شده می‌تواند سابقه باشد.")
        from .letter_registry_views import _visible_registered_letters
        if not _visible_registered_letters(actor, previous_letter.direction).filter(
            association_id=letter.association_id, pk=previous_letter.pk,
            status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED),
        ).exists():
            raise ValidationError("نامه سابقه در محدوده دسترسی شما نیست.")
    unit_ids = [intake_unit_id]
    if letter.origin_unit_id:
        unit_ids.append(letter.origin_unit_id)
    locked_units = _get_active_units(unit_ids)
    intake_unit = locked_units[int(intake_unit_id)]
    if intake_unit.association_id != letter.association_id:
        raise ValidationError("واحد دبیرخانه باید متعلق به کانون نامه باشد.")

    origin_unit = locked_units.get(letter.origin_unit_id) if letter.origin_unit_id else None
    if origin_unit is not None and origin_unit.association_id != letter.association_id:
        raise ValidationError("واحد صادرکننده متعلق به کانون نامه نیست.")

    _require_active_staff_assignment(user=actor, unit=intake_unit)
    if letter.created_by_id != actor.pk:
        raise ValidationError("فقط ایجادکننده پیش‌نویس مجاز به ثبت آن است.")

    # Freeze the official signatory and asset file names at the moment of registration.
    # File names are unique and old files are intentionally never deleted when settings change.
    if letter.direction == Letter.Direction.OUTGOING:
        from .models import AssociationLetterheadSettings
        letterhead = AssociationLetterheadSettings.objects.filter(
            association_id=letter.association_id
        ).first()
        if letterhead:
            letter.signatory_name = letterhead.president_name.strip()
            letter.signatory_title = letterhead.president_title.strip()
            letter.president_signature_snapshot = (
                letterhead.signature_image.name if letterhead.signature_image else ""
            )
            letter.president_seal_snapshot = (
                letterhead.seal_image.name if letterhead.seal_image else ""
            )
        else:
            # Backward-compatible fallback for associations not yet configured.
            # The manager can configure the official image/stamp at any time;
            # only letters registered afterwards receive those assets.
            letter.signatory_name = "رئیس کانون"
            letter.signatory_title = "رئیس کانون وکلای دادگستری استان همدان"

    now = timezone.now()
    letter.registration_number = number
    letter.status = Letter.Status.REGISTERED
    letter.registered_by = actor
    letter.registered_at = now
    letter.previous_letter = previous_letter
    letter.full_clean()
    try:
        # Keep the DB unique constraint as the final concurrency guard and
        # convert its duplicate-number race into the same Persian validation.
        with transaction.atomic():
            letter.save(
                update_fields=(
                    "registration_number",
                    "status",
                    "registered_by",
                    "registered_at",
                    "previous_letter",
                    "signatory_name",
                    "signatory_title",
                    "president_signature_snapshot",
                    "president_seal_snapshot",
                    "updated_at",
                )
            )
    except IntegrityError as exc:
        if Letter.objects.filter(
            association_id=letter.association_id,
            registration_number_normalized=normalized_number,
            direction=letter.direction,
        ).exclude(pk=letter.pk).exists():
            raise ValidationError({
                "registration_number": (
                    "این شماره ثبت قبلاً برای نامه دیگری در همین کانون استفاده شده است."
                )
            }) from exc
        raise

    intake_delivery = Delivery(
        letter=letter,
        recipient_unit=intake_unit,
        assigned_by=actor,
        status=Delivery.Status.RECEIVED,
        received_at=now,
        internal_note="ثبت و ورود به کارتابل دبیرخانه",
    )
    intake_delivery.full_clean()
    intake_delivery.save()

    common_event = {
        "delivery": intake_delivery,
        "actor": actor,
        "ip_address": ip_address,
        "user_agent": user_agent,
    }
    _record_event(
        **common_event,
        event_type=DeliveryEvent.Type.CREATED,
        description="ایجاد رکورد ورود به دبیرخانه",
        metadata={"registration_number": number},
    )
    _record_event(
        **common_event,
        event_type=DeliveryEvent.Type.REGISTERED,
        description="ثبت نامه در دبیرخانه",
        metadata={"registration_number": number},
    )
    _record_event(
        **common_event,
        event_type=DeliveryEvent.Type.RECEIVED,
        description="ورود نامه به کارتابل دبیرخانه",
    )

    # Capture the exact published workflow version for this registered letter.
    # The version is immutable; later edits will not rewrite this letter's history.
    from .workflow_services import start_letter_workflow_if_configured

    start_letter_workflow_if_configured(
        letter=letter,
        actor=actor,
        delivery=intake_delivery,
    )

    return letter, intake_delivery

@transaction.atomic
def cancel_registered_letter(
    *,
    letter_id,
    actor,
    reason,
    ip_address=None,
    user_agent="",
):
    """
    Officially cancel a registered or archived letter.

    The letter, registration number and historical records are preserved.
    All non-terminal deliveries are canceled and the active workflow is closed.
    """

    from .workflow_models import WorkflowRun

    # 1. Validate actor and cancellation reason.
    if actor is None or not getattr(actor, "is_active", False):
        raise ValidationError("حساب کاربری فعال نیست.")

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("ثبت علت ابطال الزامی است.")

    # 2. Cancellation is a registry-level operation: lock Association first,
    # then Letter -> WorkflowRun -> Delivery. Per-delivery actions do not take
    # the Association lock and therefore remain concurrent across other letters.
    try:
        association_id = Letter.objects.only("association_id").get(
            pk=letter_id
        ).association_id
        Association.objects.select_for_update().get(pk=association_id)
        letter = (
            Letter.objects.select_for_update(of=("self",))
            .select_related("association")
            .get(pk=letter_id)
        )
    except Letter.DoesNotExist as exc:
        raise ValidationError("نامه موردنظر پیدا نشد.") from exc

    workflow_run = (
        WorkflowRun.objects.select_for_update(of=("self",))
        .filter(
            letter_id=letter.pk,
            status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
        )
        .order_by("pk")
        .first()
    )

    if not letter.association.is_active:
        raise ValidationError("کانون مربوط به این نامه فعال نیست.")

    # 4. Only registered or archived letters may be canceled.
    if letter.status not in (
        Letter.Status.REGISTERED,
        Letter.Status.ARCHIVED,
    ):
        raise ValidationError(
            "فقط نامه ثبت‌شده یا بایگانی‌شده قابل ابطال است."
        )

    if not letter.registration_number or not letter.registered_at:
        raise ValidationError(
            "اطلاعات ثبت دبیرخانه نامه کامل نیست."
        )

    if LetterCancellation.objects.filter(letter_id=letter.pk).exists():
        raise ValidationError("برای این نامه قبلاً سابقه ابطال ثبت شده است.")

    # 5. Determine the authorized unit.
    if letter.direction == Letter.Direction.INCOMING:
        secretariat_unit_id = (
            OrganizationalUnit.objects.filter(
                association_id=letter.association_id,
                code__iexact="secretariat",
            )
            .values_list("pk", flat=True)
            .first()
        )

        if secretariat_unit_id is None:
            raise ValidationError(
                "واحد دبیرخانه این کانون پیدا نشد."
            )

        authorization_unit = _get_active_unit(secretariat_unit_id)

    else:
        if not letter.origin_unit_id:
            raise ValidationError(
                "واحد صادرکننده نامه مشخص نشده است."
            )

        authorization_unit = _get_active_unit(letter.origin_unit_id)

        if authorization_unit.association_id != letter.association_id:
            raise ValidationError(
                "واحد صادرکننده متعلق به کانون این نامه نیست."
            )

    # 6. Only the active manager of the authorized unit may cancel.
    _require_active_staff_assignment(
        user=actor,
        unit=authorization_unit,
    )
    _require_unit_manager_assignment(
        user=actor,
        unit=authorization_unit,
    )

    now = timezone.now()

    # 7. Lock all non-terminal deliveries.
    deliveries = list(
        Delivery.objects.select_for_update()
        .filter(letter_id=letter.pk)
        .exclude(status__in=TERMINAL_DELIVERY_STATUSES)
        .order_by("pk")
    )

    # 8. Create the immutable cancellation record.
    cancellation = LetterCancellation(
        letter=letter,
        reason=reason,
        previous_status=letter.status,
        canceled_by=actor,
        ip_address=ip_address,
        user_agent=(user_agent or "")[:500],
    )
    cancellation.full_clean()
    cancellation.save()

    # 9. Change the letter status without touching its registration number.
    letter.status = Letter.Status.CANCELED
    letter.save(update_fields=("status", "updated_at"))

    # 10. Cancel all non-terminal deliveries and append audit events.
    for delivery in deliveries :
        previous_delivery_status = delivery.status
        delivery.status = Delivery.Status.CANCELED
        delivery.completed_at = now
        delivery.save(update_fields=("status", "completed_at"))

        _record_event(
            delivery=delivery,
            event_type=DeliveryEvent.Type.CANCELED,
            actor=actor,
            description="نامه به‌صورت رسمی باطل شد.",
            ip_address=ip_address,
            user_agent=user_agent,
            metadata={
                "cancellation_id": cancellation.pk,
                "letter_id": letter.pk,
                "previous_delivery_status" : previous_delivery_status,            },
        )

    # 11. Stop an active workflow, if one exists.
    if (
        workflow_run is not None
        and workflow_run.status in (
            WorkflowRun.Status.RUNNING,
            WorkflowRun.Status.ON_HOLD,
        )
    ):
        workflow_run.status = WorkflowRun.Status.CANCELED
        workflow_run.completed_at = now
        workflow_run.current_due_at = None
        workflow_run.save(
            update_fields=(
                "status",
                "completed_at",
                "current_due_at",
            )
        )

    return letter, cancellation


@transaction.atomic
def create_register_and_route_letter(
    *,
    association_id,
    actor,
    subject,
    registration_number,
    intake_unit_id,
    direction=Letter.Direction.INCOMING,
    priority=Letter.Priority.NORMAL,
    body="",
    sender_name="",
    sender_reference_number="",
    sender_date=None,
    origin_unit_id=None,
    recipient_name="",
    recipient_organization="",
    recipient_department="",
    recipient_address="",
    recipient_title="",
    issue_date=None,
    beneficiary_name="",
    beneficiary_license_number="",
    signatory_name="",
    signatory_title="",
    registry_note="",
    previous_letter_direction=None,
    previous_letter_id=None,
    confidentiality=Letter.Confidentiality.UNIT,
    recipient_unit_id=None,
    internal_note="",
    files=None,
    ip_address=None,
    user_agent="",
):
    """Create, register and optionally make the first unit referral atomically.

    Existing authorization rules are intentionally retained: initial routing
    uses ``route_delivery_to_unit`` and therefore requires the actor to be the
    active manager of the secretariat source unit. Ordinary secretariat staff
    can still complete the one-screen creation and registration and leave the
    letter in the secretariat inbox for its manager to route.
    """
    letter = create_draft_letter(
        association_id=association_id,
        actor=actor,
        subject=subject,
        direction=direction,
        priority=priority,
        body=body,
        sender_name=sender_name,
        sender_reference_number=sender_reference_number,
        sender_date=sender_date,
        origin_unit_id=origin_unit_id,
        recipient_name=recipient_name,
        recipient_organization=recipient_organization,
        recipient_department=recipient_department,
        recipient_address=recipient_address,
        recipient_title=recipient_title,
        issue_date=issue_date,
        beneficiary_name=beneficiary_name,
        beneficiary_license_number=beneficiary_license_number,
        signatory_name=signatory_name,
        signatory_title=signatory_title,
        registry_note=registry_note,
        previous_letter_direction=previous_letter_direction,
        previous_letter_id=previous_letter_id,
        confidentiality=confidentiality,
    )

    registered_letter, intake_delivery = register_letter(
        letter_id=letter.pk,
        actor=actor,
        registration_number=registration_number,
        intake_unit_id=intake_unit_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    final_delivery = intake_delivery
    from .workflow_models import WorkflowRun
    active_run = (
        WorkflowRun.objects.filter(
            letter_id=registered_letter.pk,
            status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
        )
        .select_related("current_stage", "current_delivery")
        .first()
    )
    if active_run is not None:
        # The published first stage defines the initial recipient. A manual
        # target is accepted only when it matches that stage's organizational unit.
        if recipient_unit_id:
            requested_unit_id = getattr(recipient_unit_id, "pk", recipient_unit_id)
            if active_run.current_stage is None or active_run.current_stage.target_unit_id != requested_unit_id:
                raise ValidationError(
                    "برای این نامه گردش کار فعال است؛ مقصد اولیه باید از مرحله اول گردش کار تعیین شود."
                )
        final_delivery = active_run.current_delivery or intake_delivery
    elif recipient_unit_id:
        final_delivery = route_delivery_to_unit(
            delivery_id=intake_delivery.pk,
            recipient_unit_id=recipient_unit_id,
            actor=actor,
            internal_note=internal_note,
            ip_address=ip_address,
            user_agent=user_agent,
        )

    uploaded_files = list(files or [])
    if uploaded_files:
        upload_letter_attachments(
            letter_id=registered_letter.pk,
            actor=actor,
            files=uploaded_files,
            allow_registered=True,
        )

    return registered_letter, intake_delivery, final_delivery



@transaction.atomic
def route_delivery_to_unit(
    *,
    delivery_id,
    recipient_unit_id,
    actor,
    internal_note="",
    ip_address=None,
    user_agent="",
    allow_initial_secretariat_staff=False,
):
    """Forward a live delivery from its current unit context to another unit."""
    parent = _get_locked_delivery(delivery_id)
    _ensure_delivery_is_open(parent)
    from .workflow_services import is_workflow_controlled_delivery
    if is_workflow_controlled_delivery(parent):
        raise ValidationError(
            "این نامه دارای گردش کار فعال است؛ ارجاع به واحد بعدی فقط از اقدام مرحله جاری گردش کار مجاز است."
        )
    source_unit_ref = _get_delivery_unit(parent)
    locked_units = _get_active_units((source_unit_ref.pk, recipient_unit_id))
    source_unit = locked_units[source_unit_ref.pk]
    target_unit = locked_units[int(recipient_unit_id)]

    _require_active_staff_assignment(user=actor, unit=source_unit)
    if not can_view_confidential_delivery_content(actor=actor, delivery=parent):
        raise ValidationError("برای ارجاع این نامه، مجوز مشاهده محتوای آن را ندارید.")

    # The default service contract stays manager-only. The dedicated HTTP
    # intake flow may opt into a tightly-scoped, two-person Secretariat
    # handoff; this can never authorize self-forwarding or later-unit routing.
    initial_secretariat_staff_handoff = (
        allow_initial_secretariat_staff is True
        and parent.parent_delivery_id is None
        and parent.letter.direction == Letter.Direction.INCOMING
        and (source_unit.code or "").casefold() == "secretariat"
        and parent.status in {
            Delivery.Status.PENDING,
            Delivery.Status.RECEIVED,
            Delivery.Status.READ,
            Delivery.Status.IN_PROGRESS,
        }
        and parent.assigned_by_id != actor.pk
        and has_active_unit_role(actor, source_unit, UnitAssignment.Role.STAFF)
    )
    if not initial_secretariat_staff_handoff:
        _require_unit_manager_assignment(user=actor, unit=source_unit)
    if not target_unit.is_routable:
        raise ValidationError("این عنوان سازمانی مقصد قابل ارجاع نامه نیست.")
    if target_unit.association_id != parent.letter.association_id:
        raise ValidationError("واحد مقصد متعلق به کانون نامه نیست.")
    if target_unit.pk == source_unit.pk:
        raise ValidationError("ارجاع نامه به همان واحد فعلی مجاز نیست.")

    if parent.child_deliveries.filter(recipient_unit=target_unit).exists():
        raise ValidationError("این نامه قبلاً از همین ارجاع به واحد مقصد ارسال شده است.")

    child = Delivery(
        letter=parent.letter,
        parent_delivery=parent,
        recipient_unit=target_unit,
        assigned_by=actor,
        status=Delivery.Status.PENDING,
        internal_note=internal_note,
    )
    child.full_clean()
    child.save()

    if parent.status != Delivery.Status.FORWARDED:
        parent.status = Delivery.Status.FORWARDED
        parent.save(update_fields=("status",))

    _record_event(
        delivery=parent,
        event_type=DeliveryEvent.Type.FORWARDED,
        actor=actor,
        description="ارجاع به واحد دیگر",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"target_unit_id": target_unit.pk, "child_delivery_id": child.pk},
    )
    _record_event(
        delivery=child,
        event_type=DeliveryEvent.Type.CREATED,
        actor=actor,
        description="ایجاد ارجاع برای واحد مقصد",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"source_unit_id": source_unit.pk},
    )
    return child



@transaction.atomic
def assign_delivery_to_employee(
    *,
    delivery_id,
    recipient_user_id,
    actor,
    internal_note="",
    ip_address=None,
    user_agent="",
):
    """Create an individual child delivery from a unit inbox delivery."""
    parent = _get_locked_delivery(delivery_id)
    _ensure_delivery_is_open(parent)
    from .workflow_services import is_workflow_controlled_delivery
    if is_workflow_controlled_delivery(parent):
        raise ValidationError(
            "این نامه دارای گردش کار فعال است؛ واگذاری به کارمند فقط از اقدام واگذاری مرحله جاری مجاز است."
        )

    if not parent.recipient_unit_id:
        raise ValidationError("تخصیص مستقیم به کارمند باید از کارتابل یک واحد انجام شود.")

    unit = _get_active_unit(parent.recipient_unit_id)
    _require_active_staff_assignment(user=actor, unit=unit)
    _require_unit_manager_assignment(user=actor, unit=unit)

    from django.contrib.auth import get_user_model
    User = get_user_model()
    recipient = User.objects.select_for_update().get(pk=recipient_user_id)
    _require_active_staff_assignment(user=recipient, unit=unit, allow_association_manager=False)

    if parent.child_deliveries.filter(recipient_user=recipient).exists():
        raise ValidationError("این نامه قبلاً از همین ارجاع به این کارمند تخصیص یافته است.")

    child = Delivery(
        letter=parent.letter,
        parent_delivery=parent,
        recipient_user=recipient,
        assigned_by=actor,
        status=Delivery.Status.PENDING,
        internal_note=internal_note,
    )
    child.full_clean()
    child.save()

    if parent.status != Delivery.Status.FORWARDED:
        parent.status = Delivery.Status.FORWARDED
        parent.save(update_fields=("status",))

    _record_event(
        delivery=parent,
        event_type=DeliveryEvent.Type.FORWARDED,
        actor=actor,
        description="تخصیص نامه به کارمند واحد",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"target_user_id": recipient.pk, "child_delivery_id": child.pk},
    )
    _record_event(
        delivery=child,
        event_type=DeliveryEvent.Type.CREATED,
        actor=actor,
        description="ایجاد تحویل اختصاصی برای کارمند",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"source_unit_id": unit.pk},
    )
    _record_event(
        delivery=child,
        event_type=DeliveryEvent.Type.ASSIGNED,
        actor=actor,
        description="تخصیص به کارمند",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"recipient_user_id": recipient.pk, "unit_id": unit.pk},
    )
    return child


@transaction.atomic
def mark_delivery_received(*, delivery_id, actor, ip_address=None, user_agent=""):
    delivery = _get_locked_delivery(delivery_id)
    _ensure_letter_not_archived_for_action(delivery)
    _authorize_delivery_recipient(delivery=delivery, actor=actor)
    if delivery.status == Delivery.Status.PENDING:
        now = timezone.now()
        delivery.status = Delivery.Status.RECEIVED
        delivery.received_at = now
        delivery.save(update_fields=("status", "received_at"))
        _record_event(
            delivery=delivery,
            event_type=DeliveryEvent.Type.RECEIVED,
            actor=actor,
            description="دریافت نامه",
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return delivery

    if delivery.status in TERMINAL_DELIVERY_STATUSES:
        raise ValidationError("ارجاع بسته‌شده قابل دریافت مجدد نیست.")

    return delivery


@transaction.atomic
def mark_delivery_viewed(*, delivery_id, actor, ip_address=None, user_agent=""):
    delivery = _get_locked_delivery(delivery_id)
    _ensure_letter_not_archived_for_action(delivery)
    _authorize_delivery_recipient(delivery=delivery, actor=actor)

    if delivery.status not in (
        Delivery.Status.PENDING,
        Delivery.Status.RECEIVED,
        Delivery.Status.READ,
        Delivery.Status.IN_PROGRESS,
    ):
        raise ValidationError("ارجاع منتقل‌شده یا بسته‌شده را نمی‌توان به‌عنوان مشاهده ثبت کرد.")

    if delivery.status == Delivery.Status.PENDING:
        now = timezone.now()
        delivery.received_at = delivery.received_at or now
        delivery.status = Delivery.Status.READ
        delivery.read_at = delivery.read_at or now
        delivery.save(update_fields=("status", "received_at", "read_at"))
        _record_event(
            delivery=delivery,
            event_type=DeliveryEvent.Type.RECEIVED,
            actor=actor,
            description="دریافت خودکار هنگام مشاهده",
            ip_address=ip_address,
            user_agent=user_agent,
        )
    else:
        if delivery.status in (Delivery.Status.RECEIVED, Delivery.Status.READ):
            delivery.status = Delivery.Status.READ
        delivery.read_at = delivery.read_at or timezone.now()
        delivery.save(update_fields=("status", "read_at"))

    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.VIEWED,
        actor=actor,
        description="مشاهده نامه",
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return delivery


@transaction.atomic
def start_delivery_work(*, delivery_id, actor, description="", ip_address=None, user_agent=""):
    delivery = _get_locked_delivery(delivery_id)
    _ensure_letter_not_archived_for_action(delivery)
    _authorize_delivery_recipient(delivery=delivery, actor=actor)
    if delivery.status == Delivery.Status.IN_PROGRESS:
        return delivery
    if delivery.status not in (Delivery.Status.RECEIVED, Delivery.Status.READ):
        raise ValidationError("شروع اقدام فقط پس از دریافت یا مشاهده نامه مجاز است.")

    delivery.status = Delivery.Status.IN_PROGRESS
    delivery.save(update_fields=("status",))
    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.IN_PROGRESS,
        actor=actor,
        description=description or "شروع اقدام روی نامه",
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return delivery


@transaction.atomic
def complete_delivery(*, delivery_id, actor, description="", ip_address=None, user_agent=""):
    delivery = _get_locked_delivery(delivery_id)
    _ensure_letter_not_archived_for_action(delivery)
    from .workflow_services import is_workflow_controlled_delivery

    if is_workflow_controlled_delivery(delivery):
        raise ValidationError(
            "مختومه‌کردن نامه دارای گردش فعال فقط از طریق اقدام مرحله جاری گردش کار مجاز است."
        )
    _authorize_delivery_recipient(delivery=delivery, actor=actor)

    if delivery.status == Delivery.Status.COMPLETED:
        return delivery
    if delivery.status not in (
        Delivery.Status.RECEIVED,
        Delivery.Status.READ,
        Delivery.Status.IN_PROGRESS,
    ):
        raise ValidationError("مختومه‌کردن فقط پس از دریافت نامه مجاز است.")

    delivery.status = Delivery.Status.COMPLETED
    delivery.completed_at = timezone.now()
    delivery.save(update_fields=("status", "completed_at"))
    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.COMPLETED,
        actor=actor,
        description=description or "اقدام روی نامه مختومه شد",
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return delivery


@transaction.atomic
def return_delivery(*, delivery_id, actor, reason, ip_address=None, user_agent=""):
    delivery = _get_locked_delivery(delivery_id)
    _ensure_letter_not_archived_for_action(delivery)
    from .workflow_services import is_workflow_controlled_delivery

    if is_workflow_controlled_delivery(delivery):
        raise ValidationError(
            "عودت نامه دارای گردش فعال فقط از طریق اقدام مرحله جاری گردش کار مجاز است."
        )
    _authorize_delivery_recipient(delivery=delivery, actor=actor)
    if delivery.status not in (
        Delivery.Status.PENDING,
        Delivery.Status.RECEIVED,
        Delivery.Status.READ,
        Delivery.Status.IN_PROGRESS,
    ):
        raise ValidationError("این ارجاع در وضعیت فعلی قابل عودت نیست.")

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "ذکر علت عودت الزامی است."})

    delivery.status = Delivery.Status.RETURNED
    delivery.save(update_fields=("status",))
    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.RETURNED,
        actor=actor,
        description=reason,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return delivery

def _ensure_attachment_is_not_lawyer_signature(attachment):
    from apps.members.online_request_forms import SIGNATURE_ATTACHMENT_NAME

    filename = (
        (attachment.original_name or "")
        .replace("\\", "/")
        .rsplit("/", 1)[-1]
    )

    if (
        filename == SIGNATURE_ATTACHMENT_NAME
        or filename.startswith("__lawyer_signature__")
    ):
        raise ValidationError("فایل امضای وکیل قابل دانلود نیست.")

def _authorize_delivery_attachment_access(*, delivery, actor):
    from apps.secretariat.models import OnlineRequest
    from apps.secretariat.access import can_view_online_request
    from .confidentiality import can_view_confidential_delivery_content

    linked_request = OnlineRequest.objects.filter(
        registered_letter_id=delivery.letter_id,
    ).first()

    if (
            linked_request is not None
            and can_view_online_request(actor, linked_request)
    ) :
        return

    _authorize_delivery_content_access(
        delivery=delivery,
        actor=actor,
    )
@transaction.atomic
def get_attachment_download_target(*, delivery_id, attachment_id, actor):
    """Authorize a download and return its attachment without writing an audit event.

    The view must successfully open the stored file before it records the
    download event. This avoids audit records for missing or broken files.
    """
    delivery = _get_locked_delivery(delivery_id)
    _authorize_delivery_attachment_access(
        delivery = delivery,
        actor = actor,
    )
    try:
        attachment = LetterAttachment.objects.select_for_update().get(
            pk = attachment_id,
            letter_id = delivery.letter_id,
        )
        _ensure_attachment_is_not_lawyer_signature(attachment)
        return attachment
    except LetterAttachment.DoesNotExist as exc:
        raise ValidationError("پیوست متعلق به این نامه نیست یا پیدا نشد.") from exc


@transaction.atomic
def record_attachment_download(
    *,
    delivery_id,
    attachment_id,
    actor,
    ip_address=None,
    user_agent="",
):
    delivery = _get_locked_delivery(delivery_id)
    _authorize_delivery_attachment_access(
        delivery = delivery,
        actor = actor,
    )

    try:
        attachment = LetterAttachment.objects.select_for_update().get(
            pk=attachment_id,
            letter_id=delivery.letter_id,
        )
    except LetterAttachment.DoesNotExist as exc:
        raise ValidationError("پیوست متعلق به این نامه نیست یا پیدا نشد.") from exc
    _ensure_attachment_is_not_lawyer_signature(attachment)
    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
        actor=actor,
        description="دانلود پیوست نامه",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={
            "attachment_id": attachment.pk,
            "original_name": attachment.original_name,
        },
    )
    return attachment

@transaction.atomic
def upload_letter_attachments(*, letter_id, actor, files, allow_registered=False):
    """Validate every upload before writing any attachment to private storage."""
    if actor is None or not getattr(actor, "is_active", False):
        raise ValidationError("حساب کاربری فعال نیست.")

    letter = (
        Letter.objects.select_for_update(of=("self",))
        .select_related("association", "created_by")
        .get(pk=letter_id)
    )

    allowed_statuses = {Letter.Status.DRAFT}
    if allow_registered:
        allowed_statuses.add(Letter.Status.REGISTERED)
    if letter.status not in allowed_statuses:
        raise ValidationError(
            "فقط برای پیش‌نویس یا نامه‌ای که همین فرایند ثبت کرده است می‌توان پیوست بارگذاری کرد."
        )

    if letter.created_by_id != actor.pk:
        raise ValidationError(
            "فقط ایجادکننده پیش‌نویس مجاز به بارگذاری پیوست است."
        )
    if not letter.association.is_active:
        raise ValidationError("کانون انتخاب‌شده غیرفعال است.")

    membership = StaffMembership.objects.select_for_update().filter(
        user_id=actor.pk,
        association_id=letter.association_id,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
    ).first()
    if membership is None:
        raise ValidationError("همکاری فعال کاربر با این کانون پیدا نشد.")

    uploads = list(files or [])
    if not uploads:
        raise ValidationError({"files": "حداقل یک فایل انتخاب کنید."})

    max_size = int(getattr(settings, "SECRETARIAT_MAX_ATTACHMENT_SIZE", 20 * 1024 * 1024))
    max_count = int(getattr(settings, "SECRETARIAT_MAX_ATTACHMENTS_PER_UPLOAD", 10))
    max_total = int(getattr(settings, "SECRETARIAT_MAX_TOTAL_ATTACHMENT_SIZE", 50 * 1024 * 1024))
    if len(uploads) > max_count:
        raise ValidationError(f"در هر نوبت حداکثر {max_count} فایل قابل بارگذاری است.")

    # Validate and hash all files before the first storage write.
    prepared = []
    total_size = 0
    for uploaded_file in uploads:
        metadata = validate_uploaded_attachment(
            uploaded_file,
            max_size=max_size,
            calculate_sha256=True,
        )
        total_size += metadata["size"]
        if total_size > max_total:
            raise ValidationError("حجم مجموع پیوست‌ها از حد مجاز بیشتر است.")
        prepared.append((uploaded_file, metadata))

    created_attachments = []
    try:
        for uploaded_file, metadata in prepared:
            attachment = LetterAttachment(
                letter=letter,
                file=uploaded_file,
                original_name=metadata["original_name"],
                content_type=metadata["content_type"],
                size=metadata["size"],
                sha256=metadata["sha256"],
                uploaded_by=actor,
            )
            attachment.full_clean()
            try:
                attachment.save()
            except Exception:
                # Only delete a path after FileField has actually committed it
                # to storage; otherwise ``name`` may still be the client name.
                if attachment.file and getattr(attachment.file, "_committed", False):
                    attachment.file.storage.delete(attachment.file.name)
                raise
            created_attachments.append(attachment)
        return created_attachments
    except Exception:
        # Filesystem/object storage is not part of the database transaction.
        for attachment in created_attachments:
            if attachment.file and attachment.file.name:
                attachment.file.storage.delete(attachment.file.name)
        raise

