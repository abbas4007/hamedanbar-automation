"""Access rules shared by the Secretariat navigation and request views."""
from __future__ import annotations

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from django.db.models import F

from apps.members.models import MemberProfile
from apps.organizations.models import StaffMembership, UnitAssignment
from apps.organizations.permissions import has_active_unit_role


def _workflow_leadership_association_ids(user):
    """Use the appointment model and its legacy fallback as leadership truth."""
    from .workflow_services import workflow_leadership_association_ids
    return workflow_leadership_association_ids(user)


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

    Association leadership is intentionally excluded from operational
    reception. Leaders can inspect requests and act only through their
    configured workflow stages; they are not receptionist accounts.
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return UnitAssignment.objects.none()
    assignments = active_staff_assignments(user).filter(
        unit__code__iexact="secretariat"
    )
    # Both President and Internal Manager are leadership actors, never
    # operational receptionists, even if a legacy staff assignment remains.
    leadership_association_ids = _workflow_leadership_association_ids(user)
    return assignments.exclude(
        unit__association_id__in=leadership_association_ids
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
    leadership_association_ids = _workflow_leadership_association_ids(user)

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
    if online_request.association_id in _workflow_leadership_association_ids(user):
        return False

    if online_request.current_unit_id is not None:
        return False
    if online_request.assigned_to_id != user.pk:
        return False

    return active_online_request_reception_assignments(
        user,
        association_id=online_request.association_id,
    ).exists()


def can_process_routed_online_request(user, online_request) -> bool:
    """A staff member actively assigned to the request's current unit may view it."""
    from .online_request_models import OnlineRequest

    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
        or getattr(user, "is_superuser", False)
        or not online_request.current_unit_id
        or online_request.status != OnlineRequest.Status.IN_REVIEW
    ):
        return False
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return False
    if online_request.association_id in _workflow_leadership_association_ids(user):
        return False
    return active_staff_assignments(user).filter(
        unit_id=online_request.current_unit_id,
        unit__association_id=online_request.association_id,
    ).exists()


def can_route_online_request(user, online_request) -> bool:
    """The assigned receptionist routes first; a current unit manager may forward later."""
    from .online_request_models import OnlineRequest

    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        return False
    if online_request.current_unit_id is None:
        return can_process_online_request(user, online_request)
    if not can_process_routed_online_request(user, online_request):
        return False
    current_unit = online_request.current_unit
    return current_unit is not None and has_active_unit_role(
        user, current_unit, UnitAssignment.Role.UNIT_MANAGER
    )


def can_view_online_request(user, online_request) -> bool:
    """Receptionist, routed unit staff, association leadership, or superuser may view."""
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return False

    if getattr(user, "is_superuser", False):
        return True

    if online_request.member_profile.user_id == user.pk:
        return False

    if (
        can_process_online_request(user, online_request)
        or can_process_routed_online_request(user, online_request)
    ):
        return True

    return online_request.association_id in _workflow_leadership_association_ids(user)


def can_access_online_requests(user) -> bool:
    """Whether the online-request navigation entry should be available."""
    from .online_request_models import OnlineRequest
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return False

    if getattr(user, "is_superuser", False):
        return True

    leadership_association_ids = _workflow_leadership_association_ids(user)
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return bool(leadership_association_ids)

    if active_online_request_reception_assignments(user).exists():
        return True

    # Staff in destination units see the queue only when a request is actually
    # routed to one of their active units.
    unit_ids = active_staff_assignments(user).values_list("unit_id", flat=True)
    if OnlineRequest.objects.filter(current_unit_id__in=unit_ids).exists():
        return True

    return bool(leadership_association_ids)


# HMB_ONLINE_REQUEST_ROLE_ROUTING_V1
def can_process_routed_online_request(user, online_request) -> bool:
    """Exact recipient, active unit manager, or the currently appointed President."""
    from apps.members.models import MemberProfile
    from apps.organizations.appointment_permissions import active_organizational_appointments
    from apps.organizations.models import UnitAssignment
    from .online_request_models import OnlineRequest

    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
        or getattr(user, "is_superuser", False)
        or online_request.status != OnlineRequest.Status.IN_REVIEW
    ):
        return False

    if online_request.member_profile.user_id == user.pk:
        return False

    if online_request.routed_to_appointment_id:
        if not MemberProfile.objects.filter(user_id=user.pk).exists():
            return False
        appointments = active_organizational_appointments(
            user,
            association=online_request.association_id,
            position_code="president",
        )
        return any(item.pk == online_request.routed_to_appointment_id for item in appointments)

    if not online_request.current_unit_id:
        return False

    assignments = active_staff_assignments(user).filter(
        unit_id=online_request.current_unit_id,
        unit__association_id=online_request.association_id,
    )
    if not assignments.exists():
        return False
    if online_request.routed_to_user_id and online_request.routed_to_user_id != user.pk:
        return assignments.filter(role=UnitAssignment.Role.UNIT_MANAGER).exists()
    return True


def can_route_online_request(user, online_request) -> bool:
    """The current receptionist, assigned President, or current unit manager may route."""
    from .online_request_models import OnlineRequest

    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        return False
    if online_request.routed_to_appointment_id:
        return can_process_routed_online_request(user, online_request)
    if online_request.current_unit_id is None:
        return can_process_online_request(user, online_request)
    if not can_process_routed_online_request(user, online_request):
        return False
    from apps.organizations.models import UnitAssignment
    return has_active_unit_role(user, online_request.current_unit, UnitAssignment.Role.UNIT_MANAGER)

