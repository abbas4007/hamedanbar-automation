from django.core.exceptions import PermissionDenied

from .models import StaffMembership, UnitAssignment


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
    """Association IDs where the user holds the active internal-manager position.

    This is an association-wide appointment, not a synthetic unit assignment.
    It deliberately does not alter or impersonate any UnitAssignment record.
    """
    from .appointment_permissions import active_organizational_appointments

    appointments = active_organizational_appointments(
        user,
        position_code="internal_manager",
    )
    return {
        appointment.association_id
        for appointment in appointments
        if appointment.unit_id is None
        and appointment.position.scope == appointment.position.Scope.ASSOCIATION
    }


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
