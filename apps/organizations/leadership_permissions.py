from django.core.exceptions import PermissionDenied
from django.utils import timezone

from .leadership_models import AssociationLeadershipAssignment
from .models import StaffMembership


def active_association_leadership(user, association=None):
    """Return the current association-wide leadership assignments for a user."""
    if user is None or not getattr(user, "is_active", False):
        return AssociationLeadershipAssignment.objects.none()

    queryset = AssociationLeadershipAssignment.objects.filter(
        membership__user_id=user.pk,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__user__is_active=True,
        association__is_active=True,
        ended_at__isnull=True,
        started_at__lte=timezone.localdate(),
    )
    if association is not None:
        association_id = getattr(association, "pk", association)
        queryset = queryset.filter(association_id=association_id)

    return queryset.select_related("association", "membership", "membership__user")


def has_active_association_role(user, association, role):
    return active_association_leadership(user, association).filter(role=role).exists()


def require_active_association_role(user, association, role, message=None):
    if not has_active_association_role(user, association, role):
        raise PermissionDenied(
            message or "برای انجام این عملیات، سمت مدیریتی معتبر در این کانون لازم است."
        )
    return True
