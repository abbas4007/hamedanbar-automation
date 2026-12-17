from django.core.exceptions import PermissionDenied

from .models import StaffMembership, UnitAssignment
from .leadership_models import AssociationLeadershipAssignment


def active_unit_assignments(user, unit):
    """Active assignments for a user in one active organizational unit."""
    if user is None or not getattr(user, "is_active", False):
        return UnitAssignment.objects.none()

    return UnitAssignment.objects.filter(
        membership__user_id=user.pk,
        membership__association_id=unit.association_id,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        is_active=True,
        ended_at__isnull=True,
        unit_id=unit.pk,
        unit__is_active=True,
        unit__association__is_active=True,
    )


def managed_association_ids(user):
    """Association IDs where the user has active internal-manager leadership.

    AssociationLeadershipAssignment is canonical; active legacy employee appointments
    remain a temporary compatibility fallback until they are formally closed.
    """
    # HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: canonical employee manager role.
    from .appointment_permissions import active_organizational_appointments
    from .leadership_permissions import active_association_leadership

    leadership_ids = set(
        active_association_leadership(user)
        .filter(role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER)
        .values_list("association_id", flat=True)
    )

    # Keep active pre-policy staff appointments effective until formally closed.
    legacy_appointments = active_organizational_appointments(
        user,
        position_code="internal_manager",
    )
    legacy_ids = {
        appointment.association_id
        for appointment in legacy_appointments
        if appointment.staff_membership_id
        and appointment.unit_id is None
        and appointment.position.scope == appointment.position.Scope.ASSOCIATION
    }
    return leadership_ids | legacy_ids


def has_association_wide_management_access(user, association):
    """Whether user is the active association-wide internal manager."""
    association_id = getattr(association, "pk", association)
    if association_id is None:
        return False
    return association_id in managed_association_ids(user)


def has_active_unit_role(user, unit, role):
    if active_unit_assignments(user, unit).filter(role=role).exists():
        return True

    # The internal manager is authorized to perform unit-manager operations
    # throughout the association, while each unit keeps its own appointed lead.
    if role == UnitAssignment.Role.UNIT_MANAGER:
        if not getattr(unit, "is_active", False):
            return False
        if not getattr(getattr(unit, "association", None), "is_active", False):
            return False
        return has_association_wide_management_access(user, unit.association_id)
    return False


def require_active_unit_role(user, unit, role, message=None):
    if not has_active_unit_role(user, unit, role):
        raise PermissionDenied(
            message or "برای انجام این عملیات، نقش مسئول همین واحد لازم است."
        )
    return True

# INTERNAL_MANAGER_SCOPE_V1
