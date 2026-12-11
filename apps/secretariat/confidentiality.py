from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.organizations.models import (
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.organizations.appointment_models import MemberAssociationMembership
from apps.organizations.permissions import has_active_unit_role

from .models import Letter


def _is_active_user(user):
    return user is not None and getattr(user, "is_active", False)


def _active_association_ids(user):
    if not _is_active_user(user):
        return set()

    staff_association_ids = set(
        StaffMembership.objects.filter(
            user_id=user.pk,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            association__is_active=True,
        ).values_list("association_id", flat=True)
    )
    professional_association_ids = set(
        MemberAssociationMembership.objects.filter(
            member_profile__user_id=user.pk,
            member_profile__membership_status="active",
            member_profile__user__is_active=True,
            ended_at__isnull=True,
            association__is_active=True,
        ).values_list("association_id", flat=True)
    )
    return staff_association_ids | professional_association_ids


def _active_manager_unit_ids(user):
    if not _is_active_user(user):
        return set()

    return set(
        UnitAssignment.objects.filter(
            membership__user_id=user.pk,
            membership__status=StaffMembership.Status.ACTIVE,
            membership__ended_at__isnull=True,
            membership__association__is_active=True,
            role=UnitAssignment.Role.UNIT_MANAGER,
            is_active=True,
            ended_at__isnull=True,
            unit__is_active=True,
            unit__association__is_active=True,
        ).values_list("unit_id", flat=True)
    )


def can_set_letter_confidentiality(
    *,
    actor,
    association_id,
    direction,
    origin_unit=None,
):
    """
    Incoming letters:
        Only the active Secretariat unit manager may classify them.

    Outgoing/internal letters:
        Only the active manager of the originating unit may classify them.
    """
    if not _is_active_user(actor) or not association_id:
        return False

    if direction == Letter.Direction.INCOMING:
        unit = OrganizationalUnit.objects.filter(
            association_id=association_id,
            code__iexact="secretariat",
            is_active=True,
            association__is_active=True,
        ).first()
    else:
        unit = origin_unit

    if unit is None or unit.association_id != association_id:
        return False

    return has_active_unit_role(
        actor,
        unit,
        UnitAssignment.Role.UNIT_MANAGER,
    )


def require_letter_confidentiality_authority(
    *,
    actor,
    association_id,
    direction,
    origin_unit=None,
):
    if not can_set_letter_confidentiality(
        actor=actor,
        association_id=association_id,
        direction=direction,
        origin_unit=origin_unit,
    ):
        raise ValidationError(
            "تعیین سطح محرمانگی فقط توسط مسئول فعال واحد مربوط مجاز است."
        )


def delivery_context_unit(delivery):
    """
    Find the nearest organizational unit in a delivery's ancestry.
    A personal delivery inherits its organizational context from its parent.
    """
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


def is_delivery_unit_manager(actor, delivery):
    if not _is_active_user(actor):
        return False

    unit = delivery_context_unit(delivery)
    if unit is None:
        return False

    return has_active_unit_role(
        actor,
        unit,
        UnitAssignment.Role.UNIT_MANAGER,
    )


def can_view_confidential_delivery_content(
    *,
    actor,
    delivery,
    active_association_ids=None,
    manager_unit_ids=None,
):
    """
    Central policy for confidential letter content.

    Ordinary (unit-level) letters remain subject to the normal delivery and
    workflow authorization checks. Confidential letters are visible only to
    the exact named recipient with an active association membership, or to
    the active manager of the nearest organizational unit in the delivery
    ancestry.

    Optional precomputed sets are used by batch views to avoid N+1 queries.
    They must be derived from the same active membership/assignment rules as
    _active_association_ids() and _active_manager_unit_ids().
    """
    if not _is_active_user(actor):
        return False

    letter = delivery.letter

    if letter.confidentiality == Letter.Confidentiality.UNIT:
        return True

    if letter.confidentiality != Letter.Confidentiality.CONFIDENTIAL:
        # Fail closed for unknown or invalid confidentiality values.
        return False

    if delivery.recipient_user_id == actor.pk:
        allowed_associations = (
            _active_association_ids(actor)
            if active_association_ids is None
            else active_association_ids
        )
        return letter.association_id in allowed_associations

    if manager_unit_ids is None:
        return is_delivery_unit_manager(actor, delivery)

    # Match delivery_context_unit(): the closest unit in the ancestry defines
    # the organizational context. A manager of an older parent unit must not
    # inherit access when the delivery has since been routed to another unit.
    current = delivery
    visited = set()
    while current is not None:
        if current.pk in visited:
            return False
        visited.add(current.pk)
        if current.recipient_unit_id:
            return current.recipient_unit_id in manager_unit_ids
        current = current.parent_delivery
    return False




def filter_visible_content_deliveries(actor, queryset):
    """
    Restrict a Delivery queryset to records whose letter content the actor
    is allowed to see.

    The manager check walks the delivery ancestry, so it also works for
    nested personal/workflow assignments.
    """
    if not _is_active_user(actor):
        return queryset.none()

    active_associations = _active_association_ids(actor)
    manager_unit_ids = _active_manager_unit_ids(actor)

    related_paths = ["recipient_unit"]
    for depth in range(1, 9):
        related_paths.append(
            "__".join(["parent_delivery"] * depth + ["recipient_unit"])
        )

    confidential_candidates = (
        queryset.filter(
            letter__confidentiality=Letter.Confidentiality.CONFIDENTIAL
        )
        .select_related(*related_paths)
        .order_by()
    )

    allowed_ids = []

    for delivery in confidential_candidates.iterator(chunk_size=200):
        # A specifically named active employee is allowed to see their own
        # individual delivery, including a workflow-specific assignment.
        if (
            delivery.recipient_user_id == actor.pk
            and delivery.letter.association_id in active_associations
        ):
            allowed_ids.append(delivery.pk)
            continue

        # A responsible unit employee can see confidential deliveries
        # addressed to their unit or to a named person within that unit.
        current = delivery
        visited = set()

        while current is not None:
            if current.pk in visited:
                break

            visited.add(current.pk)

            if current.recipient_unit_id in manager_unit_ids:
                allowed_ids.append(delivery.pk)
                break

            current = current.parent_delivery

    return queryset.filter(
        Q(letter__confidentiality=Letter.Confidentiality.UNIT)
        | Q(pk__in=allowed_ids)
    )