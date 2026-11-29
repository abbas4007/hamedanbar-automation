from django import template

from apps.members.models import MemberProfile
from apps.organizations.models import StaffMembership, UnitAssignment

register = template.Library()

EMPLOYEES_GROUP_NAME = "Employees"
MANAGERS_GROUP_NAME = "Managers"


@register.filter
def can_access_management_dashboard(user):
    if not user or not user.is_authenticated or not user.is_active:
        return False

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return False

    groups = set(
        user.groups.filter(
            name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
        ).values_list("name", flat=True)
    )

    if not groups:
        return False

    memberships = StaffMembership.objects.filter(
        user=user,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
        association__is_active=True,
    )

    if not memberships.exists():
        return False

    if MANAGERS_GROUP_NAME in groups:
        return True

    return UnitAssignment.objects.filter(
        membership__in=memberships,
        role=UnitAssignment.Role.UNIT_MANAGER,
        is_active=True,
        ended_at__isnull=True,
        unit__is_active=True,
        unit__association__is_active=True,
    ).exists()