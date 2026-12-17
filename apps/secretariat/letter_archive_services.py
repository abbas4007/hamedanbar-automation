"""Final archival and controlled reopening for registered correspondence.

A letter remains one immutable correspondence record; only its status changes.
Delivery rows and append-only events remain in place as the complete audit trail.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.organizations.models import OrganizationalUnit, UnitAssignment

from .models import Delivery, DeliveryEvent, Letter


ACTIVE_DELIVERY_STATUSES = (
    Delivery.Status.PENDING,
    Delivery.Status.RECEIVED,
    Delivery.Status.READ,
    Delivery.Status.IN_PROGRESS,
)
BRANCHED_DELIVERY_STATUSES = (
    Delivery.Status.FORWARDED,
    Delivery.Status.RETURNED,
)


def letter_ready_for_archive(letter):
    """True only when every leaf and any configured workflow are fully resolved."""
    from .workflow_models import WorkflowRun

    if WorkflowRun.objects.filter(
        letter_id=letter.pk,
        status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
    ).exists():
        return False
    deliveries = Delivery.objects.filter(letter_id=letter.pk)
    if not deliveries.exists():
        return False
    if deliveries.filter(status__in=ACTIVE_DELIVERY_STATUSES).exists():
        return False
    # A forwarded/returned row is resolved only when it has a child delivery.
    if deliveries.filter(
        status__in=BRANCHED_DELIVERY_STATUSES,
        child_deliveries__isnull=True,
    ).exists():
        return False
    # A wholly canceled tree is not considered completed correspondence.
    return deliveries.filter(status=Delivery.Status.COMPLETED).exists()


def _leaf_delivery(letter_id):
    return (
        Delivery.objects.filter(letter_id=letter_id, child_deliveries__isnull=True)
        .select_related("recipient_unit", "recipient_user", "parent_delivery")
        .order_by("-sent_at", "-pk")
        .first()
    )


def _delivery_unit(delivery):
    current = delivery
    visited = set()
    while current is not None:
        if current.pk in visited:
            return None
        visited.add(current.pk)
        if current.recipient_unit_id:
            return current.recipient_unit
        current = current.parent_delivery
    return None


def can_manage_letter_archive(*, user, letter, delivery=None):
    """Association leadership or a manager of the final responsible unit."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    try:
        from .workflow_services import require_workflow_manager
        require_workflow_manager(user=user, association=letter.association)
        return True
    except PermissionDenied:
        pass

    delivery = delivery or _leaf_delivery(letter.pk)
    unit = _delivery_unit(delivery) if delivery else None
    if unit is None:
        return False
    return UnitAssignment.objects.filter(
        membership__user=user,
        membership__association_id=letter.association_id,
        membership__status="active",
        membership__ended_at__isnull=True,
        membership__association__is_active=True,
        unit=unit,
        unit__is_active=True,
        is_active=True,
        ended_at__isnull=True,
        role=UnitAssignment.Role.UNIT_MANAGER,
    ).exists()


@transaction.atomic
def archive_letter(*, letter_id, actor, description=""):
    """Finalize a registered letter after the entire delivery tree is resolved."""
    letter = (
        Letter.objects.select_for_update(of=("self",))
        .select_related("association")
        .get(pk=letter_id)
    )
    if letter.status != Letter.Status.REGISTERED:
        raise ValidationError("فقط نامه ثبت‌شده و فعال قابل بایگانی نهایی است.")
    if not letter_ready_for_archive(letter):
        raise ValidationError(
            "تا زمانی که همه ارجاع‌ها تکمیل یا تعیین‌تکلیف نشده‌اند، بایگانی نهایی مجاز نیست."
        )
    leaf = _leaf_delivery(letter.pk)
    if leaf is None:
        raise ValidationError("برای این نامه سابقه ارجاع قابل بایگانی پیدا نشد.")
    if not can_manage_letter_archive(user=actor, letter=letter, delivery=leaf):
        raise PermissionDenied("فقط مسئول واحد نهایی یا مدیر مجاز کانون می‌تواند نامه را بایگانی کند.")

    now = timezone.now()
    letter.status = Letter.Status.ARCHIVED
    letter.archived_at = now
    letter.archived_by = actor
    letter.save(update_fields=("status", "archived_at", "archived_by", "updated_at"))
    DeliveryEvent.objects.create(
        delivery=leaf,
        event_type=DeliveryEvent.Type.ARCHIVED,
        actor=actor,
        description=(description or "گردش اداری نامه پس از تکمیل همه ارجاع‌ها بایگانی نهایی شد.")[:5000],
        metadata={"letter_status": Letter.Status.ARCHIVED, "archived_at": now.isoformat()},
    )
    return letter


@transaction.atomic
def reopen_archived_letter(*, letter_id, actor, reason):
    """Reopen the same Letter and append a new delivery branch; never copy it."""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "ذکر علت بازگشایی نامه الزامی است."})

    letter = (
        Letter.objects.select_for_update(of=("self",))
        .select_related("association", "origin_unit")
        .get(pk=letter_id)
    )
    if letter.status != Letter.Status.ARCHIVED:
        raise ValidationError("فقط نامه بایگانی‌شده قابل بازگشایی است.")
    leaf = _leaf_delivery(letter.pk)
    if leaf is None:
        raise ValidationError("سابقه ارجاع نهایی نامه پیدا نشد.")
    if not can_manage_letter_archive(user=actor, letter=letter, delivery=leaf):
        raise PermissionDenied("فقط مسئول واحد نهایی یا مدیر مجاز کانون می‌تواند نامه را بازگشایی کند.")

    target_unit = _delivery_unit(leaf)
    if target_unit is None or not target_unit.is_active:
        raise ValidationError("واحد مسئول برای بازگشایی نامه فعال نیست؛ ابتدا ساختار سازمانی را اصلاح کنید.")
    if target_unit.association_id != letter.association_id or not target_unit.is_routable:
        raise ValidationError("واحد مقصد بازگشایی معتبر یا قابل ارجاع نیست.")

    reopened = Delivery(
        letter=letter,
        parent_delivery=leaf,
        recipient_unit=target_unit,
        assigned_by=actor,
        status=Delivery.Status.PENDING,
        internal_note=f"بازگشایی از بایگانی: {reason}",
    )
    reopened.full_clean()
    reopened.save()

    old_archived_at = letter.archived_at.isoformat() if letter.archived_at else None
    old_archived_by_id = letter.archived_by_id
    letter.status = Letter.Status.REGISTERED
    letter.archived_at = None
    letter.archived_by = None
    letter.save(update_fields=("status", "archived_at", "archived_by", "updated_at"))

    DeliveryEvent.objects.create(
        delivery=leaf,
        event_type=DeliveryEvent.Type.REOPENED,
        actor=actor,
        description=f"نامه از بایگانی بازگشایی شد: {reason}",
        metadata={
            "new_delivery_id": reopened.pk,
            "previous_archived_at": old_archived_at,
            "previous_archived_by_id": old_archived_by_id,
        },
    )
    DeliveryEvent.objects.create(
        delivery=reopened,
        event_type=DeliveryEvent.Type.CREATED,
        actor=actor,
        description="ارجاع مجدد نامه پس از بازگشایی از بایگانی",
        metadata={"parent_delivery_id": leaf.pk, "reason": reason},
    )
    return letter, reopened
