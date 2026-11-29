"""Access rules shared by the Secretariat navigation and request views."""
from __future__ import annotations

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from django.db.models import F

from apps.members.models import MemberProfile
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.leadership_permissions import active_association_leadership
from apps.organizations.models import StaffMembership, UnitAssignment


def active_staff_assignments(user):
    """Return the user's current assignments to active organizational units."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return UnitAssignment.objects.none()
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return UnitAssignment.objects.none()
    if not user.groups.filter(
        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
    ).exists():
        return UnitAssignment.objects.none()

    return UnitAssignment.objects.filter(
        membership__user_id=user.pk,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__association__is_active=True,
        membership__association_id=F("unit__association_id"),
        membership__user__is_active=True,
        is_active=True,
        ended_at__isnull=True,
        unit__is_active=True,
        unit__association__is_active=True,
    ).select_related("unit", "unit__association", "membership")


def active_secretariat_assignments(user):
    """Return Secretariat assignments that are allowed to process lawyer requests.

    The association-wide Internal Manager role is intentionally excluded from
    the general lawyer-request queue. That role can inspect only workflow items
    currently assigned to it through the workflow runtime.
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return UnitAssignment.objects.none()
    assignments = active_staff_assignments(user).filter(
        unit__code__iexact="secretariat"
    )
    internal_manager_association_ids = active_association_leadership(user).filter(
        role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
    ).values_list("association_id", flat=True)
    return assignments.exclude(
        unit__association_id__in=internal_manager_association_ids
    )


def can_access_online_requests(user) -> bool:
    """Whether this user may access the general lawyer-request queue."""
    return active_secretariat_assignments(user).exists()
