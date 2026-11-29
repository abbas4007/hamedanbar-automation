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


def has_active_unit_role(user, unit, role):
    return active_unit_assignments(user, unit).filter(role=role).exists()


def require_active_unit_role(user, unit, role, message=None):
    if not has_active_unit_role(user, unit, role):
        raise PermissionDenied(
            message or "برای انجام این عملیات، نقش مسئول همین واحد لازم است."
        )
    return True
