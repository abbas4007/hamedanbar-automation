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


ONLINE_REQUEST_LEADERSHIP_ROLES = (
    AssociationLeadershipAssignment.Role.PRESIDENT,
    AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
)


def active_online_request_reception_assignments(user, association_id=None):
    """Active Secretariat assignments eligible for online-request reception."""
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return UnitAssignment.objects.none()

    # Association leadership has read-only access to online requests and
    # must never qualify as the operational receptionist.
    leadership_association_ids = (
        active_association_leadership(user)
        .filter(role__in=ONLINE_REQUEST_LEADERSHIP_ROLES)
        .values_list("association_id", flat=True)
    )

    assignments = (
        active_staff_assignments(user)
        .filter(unit__code__iexact="secretariat")
        .exclude(unit__association_id__in=leadership_association_ids)
    )

    if association_id is not None:
        assignments = assignments.filter(
            unit__association_id=association_id
        )

    return assignments


def can_process_online_request(user, online_request) -> bool:
    """Only the currently assigned, active Secretariat receptionist can act."""
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
        or getattr(user, "is_superuser", False)
    ):
        return False

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return False
    # Association leadership has read-only access, not reception privileges.
    if active_association_leadership(
        user,
        online_request.association_id,
    ).filter(role__in=ONLINE_REQUEST_LEADERSHIP_ROLES).exists():
        return False

    if online_request.assigned_to_id != user.pk:
        return False

    return active_online_request_reception_assignments(
        user,
        association_id=online_request.association_id,
    ).exists()


def can_view_online_request(user, online_request) -> bool:
    """Receptionist, association leadership, or global superuser may view."""
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return False

    if getattr(user, "is_superuser", False):
        return True

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return False

    if can_process_online_request(user, online_request):
        return True

    return active_association_leadership(
        user,
        online_request.association_id,
    ).filter(role__in=ONLINE_REQUEST_LEADERSHIP_ROLES).exists()


def can_access_online_requests(user) -> bool:
    """Whether the online-request navigation entry should be available."""
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return False

    if getattr(user, "is_superuser", False):
        return True

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return False

    if active_online_request_reception_assignments(user).exists():
        return True

    return active_association_leadership(user).filter(
        role__in=ONLINE_REQUEST_LEADERSHIP_ROLES
    ).exists()
