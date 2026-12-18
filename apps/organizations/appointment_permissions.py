from django.core.exceptions import PermissionDenied
from django.db.models import F, Q
from django.utils import timezone

from .appointment_models import OrganizationalAppointment
from .models import OrganizationalUnit, StaffMembership


def _unit_chain_is_active(unit_id, association_id, unit_map):
    """
    Ensure the selected unit and all its ancestors are active
    and belong to the same association.
    """
    visited = set()

    while unit_id is not None:
        if unit_id in visited:
            return False

        visited.add(unit_id)
        unit = unit_map.get(unit_id)

        if unit is None:
            return False

        if (
            not unit.is_active
            or unit.association_id != association_id
        ):
            return False

        unit_id = unit.parent_id

    return True


def _appointment_source_is_eligible(appointment):
    """Check whether the appointment's source can currently hold the role."""

    position = appointment.position

    if appointment.member_association_membership_id:
        membership = appointment.member_association_membership
        profile = membership.member_profile

        if not position.allow_members:
            return False

        if (
            position.eligible_member_types
            and profile.member_type not in position.eligible_member_types
        ):
            return False

        return membership.is_eligible_for_appointment

    if appointment.staff_membership_id:
        membership = appointment.staff_membership

        return (
            position.allow_staff
            and membership.status == StaffMembership.Status.ACTIVE
            and membership.ended_at is None
            and membership.user.is_active
            and membership.association.is_active
        )

    return False


def active_organizational_appointments(
    user,
    association=None,
    position_code=None,
    unit=None,
):
    """
    Return the user's currently valid organizational appointments.

    The return value is a list of OrganizationalAppointment instances,
    not a QuerySet, because unit hierarchy and JSON eligibility rules
    require additional Python-side validation.
    """

    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return []

    today = timezone.localdate()

    queryset = (
        OrganizationalAppointment.objects
        .filter(
            ended_at__isnull=True,
            started_at__lte=today,
            association__is_active=True,
            position__is_active=True,
            position__association_id=F("association_id"),
        )
        .filter(
            Q(
                member_association_membership__isnull=False,
                member_association_membership__ended_at__isnull=True,
                member_association_membership__association_id=F(
                    "association_id"
                ),
                member_association_membership__member_profile__membership_status="active",
                member_association_membership__member_profile__user__is_active=True,
            )
            |
            Q(
                staff_membership__isnull=False,
                staff_membership__status=StaffMembership.Status.ACTIVE,
                staff_membership__ended_at__isnull=True,
                staff_membership__association_id=F("association_id"),
                staff_membership__user__is_active=True,
            )
        )
        .filter(
            Q(unit__isnull=True)
            | Q(unit__association_id=F("association_id"))
        )
        .filter(
            Q(
                member_association_membership__member_profile__user_id=user.pk
            )
            |
            Q(staff_membership__user_id=user.pk)
        )
        .select_related(
            "association",
            "position",
            "unit",
            "member_association_membership__association",
            "member_association_membership__member_profile__user",
            "staff_membership__association",
            "staff_membership__user",
        )
        .order_by("pk")
    )

    if association is not None:
        association_id = getattr(association, "pk", association)
        queryset = queryset.filter(association_id=association_id)

    if position_code is not None:
        queryset = queryset.filter(position__code=position_code)

    if unit is not None:
        unit_id = getattr(unit, "pk", unit)
        queryset = queryset.filter(unit_id=unit_id)

    appointments = list(queryset)

    if not appointments:
        return []

    # Load all units of the relevant associations in one query.
    association_ids = {
        appointment.association_id
        for appointment in appointments
    }

    unit_map = OrganizationalUnit.objects.filter(
        association_id__in=association_ids
    ).only(
        "id",
        "association_id",
        "parent_id",
        "is_active",
        "unit_type",
    ).in_bulk()

    valid_appointments = []

    for appointment in appointments:
        position = appointment.position
        appointment_unit = appointment.unit

        # Validate association-wide or unit-specific scope.
        if position.scope == position.Scope.ASSOCIATION:
            if appointment.unit_id is not None:
                continue

        elif position.scope == position.Scope.UNIT:
            if appointment.unit_id is None:
                continue

            if not _unit_chain_is_active(
                appointment.unit_id,
                appointment.association_id,
                unit_map,
            ):
                continue

            if (
                position.unit_type
                and appointment_unit.unit_type != position.unit_type
            ):
                continue

        else:
            continue

        if not _appointment_source_is_eligible(appointment):
            continue

        valid_appointments.append(appointment)

    return valid_appointments


def active_unit_appointment_ids(user, association=None):
    """IDs of active, unit-scoped organizational appointments held by a user.

    Association-wide leadership appointments deliberately do not grant access
    to every unit mailbox. Each returned unit is validated by the centralized
    appointment eligibility and active-hierarchy checks above.
    """
    appointments = active_organizational_appointments(
        user,
        association=association,
    )
    return {
        appointment.unit_id
        for appointment in appointments
        if (
            appointment.unit_id is not None
            and appointment.unit.is_routable
            and appointment.position.scope == appointment.position.Scope.UNIT
        )
    }


def has_active_unit_appointment(user, unit):
    """Whether the user currently holds an eligible appointment in this unit."""
    if unit is None or not getattr(unit, "is_active", False):
        return False
    if not getattr(getattr(unit, "association", None), "is_active", False):
        return False
    return unit.pk in active_unit_appointment_ids(
        user,
        association=unit.association_id,
    )


def has_active_organizational_position(
    user,
    association,
    position_code,
    unit=None,
):
    """Check whether a user currently holds a specific organizational position."""

    return bool(
        active_organizational_appointments(
            user,
            association=association,
            position_code=position_code,
            unit=unit,
        )
    )


def require_active_organizational_position(
    user,
    association,
    position_code,
    unit=None,
    message=None,
):
    """Raise PermissionDenied unless the user holds the requested position."""

    if not has_active_organizational_position(
        user,
        association,
        position_code,
        unit=unit,
    ):
        raise PermissionDenied(
            message or "برای انجام این عملیات، سمت سازمانی معتبر لازم است."
        )

    return True

from django.core.exceptions import PermissionDenied


def require_appointment_permission(
    user,
    permission_codename,
    message=None,
):
    """
    Require an active authenticated user with a Django permission.
    """

    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        raise PermissionDenied(
            message or "دسترسی لازم برای این عملیات را ندارید."
        )

    permission = f"organizations.{permission_codename}"

    if not user.has_perm(permission):
        raise PermissionDenied(
            message or "مجوز لازم برای انجام این عملیات را ندارید."
        )

    return True