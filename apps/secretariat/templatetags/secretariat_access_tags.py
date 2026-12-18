"""Template filters for staff navigation visibility."""
from django import template

from apps.secretariat.access import (
    active_staff_assignments,
    can_access_online_requests as user_can_access_online_requests,
)
from apps.organizations.appointment_permissions import active_unit_appointment_ids
from apps.organizations.permissions import managed_association_ids

register = template.Library()


@register.filter
def has_active_unit_assignment(user):
    """Show unit inbox and registers only when the user has an active unit."""
    return active_staff_assignments(user).exists()



@register.filter
def has_active_unit_inbox_access(user):
    """Show the correspondence inbox to staff, unit appointees and internal managers."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    return (
        active_staff_assignments(user).exists()
        or bool(active_unit_appointment_ids(user))
        or bool(managed_association_ids(user))
    )

@register.filter
def can_access_online_requests(user):
    """Show the lawyer-request menu only to authorized Secretariat staff."""
    return user_can_access_online_requests(user)
