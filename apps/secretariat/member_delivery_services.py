"""Business services for sending registered secretariat letters to members.

This is deliberately separate from employee assignment: a MemberProfile user
is not a staff member and must never be forced through StaffMembership.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.members.models import MemberProfile
from apps.accounts.managers import MEMBERS_GROUP_NAME
from apps.organizations.models import UnitAssignment

from .models import Delivery, DeliveryEvent, Letter, LetterAttachment
from .services import (
    _ensure_delivery_is_open,
    _get_active_unit,
    _record_event,
    _require_active_staff_assignment,
    _require_unit_manager_assignment,
    _get_locked_delivery as _get_secretariat_locked_delivery,
)


SECRETARIAT_UNIT_CODE = "secretariat"


def _get_locked_delivery(delivery_id):
    try:
        return _get_secretariat_locked_delivery(delivery_id)
    except Delivery.DoesNotExist as exc:
        raise ValidationError("ارجاع موردنظر پیدا نشد.") from exc


def _get_locked_member_delivery(*, delivery_id, actor):
    delivery = _get_locked_delivery(delivery_id)
    if not getattr(actor, "is_active", False):
        raise ValidationError("حساب کاربری فعال نیست.")
    if not MemberProfile.objects.filter(user_id=actor.pk).exists() or not actor.groups.filter(name=MEMBERS_GROUP_NAME).exists():
        raise ValidationError("این عملیات فقط برای حساب فعال گروه اعضای کانون دارای پرونده عضویت مجاز است.")
    if delivery.recipient_user_id != actor.pk or delivery.recipient_unit_id:
        raise ValidationError("این ابلاغیه به حساب کاربری شما تحویل نشده است.")
    if delivery.parent_delivery_id is None:
        raise ValidationError("منشأ سازمانی این ابلاغیه مشخص نیست.")

    parent = delivery.parent_delivery
    if (
        not parent.recipient_unit_id
        or parent.recipient_unit.code.casefold() != SECRETARIAT_UNIT_CODE
        or parent.letter_id != delivery.letter_id
    ):
        raise ValidationError("این ابلاغیه از مسیر معتبر دبیرخانه صادر نشده است.")
    return delivery


@transaction.atomic
def send_registered_letter_to_member(
    *,
    parent_delivery_id,
    member_profile_id,
    actor,
    internal_note="",
    ip_address=None,
    user_agent="",
):
    """Create an individual lawyer delivery from the secretariat unit inbox."""
    parent = _get_locked_delivery(parent_delivery_id)
    _ensure_delivery_is_open(parent)

    # A configured workflow owns every transition and final dispatch for this
    # letter. The legacy direct-to-member endpoint must not bypass its stage.
    from .workflow_services import is_workflow_controlled_delivery

    if is_workflow_controlled_delivery(parent):
        raise ValidationError(
            "این نامه تحت کنترل گردش کار است؛ ارسال مستقیم ابلاغ به عضو مجاز نیست."
        )

    if not parent.recipient_unit_id:
        raise ValidationError("ارسال ابلاغ به عضو باید از کارتابل واحد دبیرخانه انجام شود.")

    unit = _get_active_unit(parent.recipient_unit_id)
    if unit.code.casefold() != SECRETARIAT_UNIT_CODE:
        raise ValidationError("ارسال مستقیم به عضو فقط از واحد دبیرخانه مجاز است.")

    _require_active_staff_assignment(user=actor, unit=unit)
    if parent.letter.confidentiality == Letter.Confidentiality.CONFIDENTIAL:
        _require_unit_manager_assignment(user=actor, unit=unit)

    if parent.letter.status != Letter.Status.REGISTERED:
        raise ValidationError("ابتدا باید نامه در دبیرخانه ثبت نهایی شود.")
    if parent.letter.association_id != unit.association_id:
        raise ValidationError("کانون نامه با کانون واحد دبیرخانه یکسان نیست.")

    profile = (
        MemberProfile.objects.select_for_update()
        .select_related("user")
        .filter(
            pk=member_profile_id,
            user__is_active=True,
            user__groups__name=MEMBERS_GROUP_NAME,
        )
        .first()
    )
    if profile is None:
        raise ValidationError("عضو انتخاب‌شده وجود ندارد یا حساب او غیرفعال است.")

    recipient = profile.user
    if parent.child_deliveries.filter(recipient_user_id=recipient.pk).exists():
        raise ValidationError("این نامه قبلاً برای این عضو از همین ارجاع ارسال شده است.")

    child = Delivery(
        letter=parent.letter,
        parent_delivery=parent,
        recipient_user=recipient,
        assigned_by=actor,
        status=Delivery.Status.PENDING,
        internal_note=(internal_note or "").strip(),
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
        description="ارسال ابلاغ به عضو کانون",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={
            "recipient_user_id": recipient.pk,
            "member_profile_id": profile.pk,
            "child_delivery_id": child.pk,
        },
    )
    _record_event(
        delivery=child,
        event_type=DeliveryEvent.Type.CREATED,
        actor=actor,
        description="ایجاد ابلاغ اختصاصی برای عضو کانون",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"source_unit_id": unit.pk},
    )
    return child


@transaction.atomic
def mark_member_delivery_viewed(*, delivery_id, actor, ip_address=None, user_agent=""):
    """Record the first authenticated opening of a member's e-notice."""
    delivery = _get_locked_member_delivery(delivery_id=delivery_id, actor=actor)
    if delivery.status not in (
        Delivery.Status.PENDING,
        Delivery.Status.RECEIVED,
        Delivery.Status.READ,
    ):
        raise ValidationError("این ابلاغیه در وضعیت فعلی قابل مشاهده نیست.")

    if delivery.read_at is not None:
        return delivery

    now = timezone.now()
    update_fields = ["read_at"]
    delivery.read_at = now

    if delivery.status == Delivery.Status.PENDING:
        delivery.received_at = delivery.received_at or now
        delivery.status = Delivery.Status.READ
        update_fields.extend(("received_at", "status"))
        _record_event(
            delivery=delivery,
            event_type=DeliveryEvent.Type.RECEIVED,
            actor=actor,
            description="دریافت خودکار هنگام مشاهده ابلاغیه",
            ip_address=ip_address,
            user_agent=user_agent,
        )
    elif delivery.status == Delivery.Status.RECEIVED:
        delivery.status = Delivery.Status.READ
        update_fields.append("status")

    delivery.save(update_fields=tuple(update_fields))
    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.VIEWED,
        actor=actor,
        description="مشاهده ابلاغیه توسط عضو",
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return delivery


@transaction.atomic
def get_member_attachment_download_target(*, delivery_id, attachment_id, actor):
    """Authorize the member download before the view opens the private file."""
    delivery = _get_locked_member_delivery(delivery_id=delivery_id, actor=actor)
    if delivery.read_at is None:
        raise ValidationError("برای دریافت پیوست، ابتدا ابلاغیه را باز و مشاهده کنید.")

    try:
        return LetterAttachment.objects.select_for_update().get(
            pk=attachment_id,
            letter_id=delivery.letter_id,
        )
    except LetterAttachment.DoesNotExist as exc:
        raise ValidationError("پیوست متعلق به این ابلاغیه نیست یا پیدا نشد.") from exc


@transaction.atomic
def record_member_attachment_download(
    *, delivery_id, attachment_id, actor, ip_address=None, user_agent=""
):
    delivery = _get_locked_member_delivery(delivery_id=delivery_id, actor=actor)
    if delivery.read_at is None:
        raise ValidationError("برای دریافت پیوست، ابتدا ابلاغیه را باز و مشاهده کنید.")

    try:
        attachment = LetterAttachment.objects.select_for_update().get(
            pk=attachment_id,
            letter_id=delivery.letter_id,
        )
    except LetterAttachment.DoesNotExist as exc:
        raise ValidationError("پیوست متعلق به این ابلاغیه نیست یا پیدا نشد.") from exc

    _record_event(
        delivery=delivery,
        event_type=DeliveryEvent.Type.ATTACHMENT_DOWNLOADED,
        actor=actor,
        description="دانلود پیوست توسط عضو",
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={
            "attachment_id": attachment.pk,
            "original_name": attachment.original_name,
        },
    )
    return attachment
