"""Template filters for staff navigation visibility."""
from django import template

from apps.secretariat.access import (
    active_staff_assignments,
    can_access_online_requests as user_can_access_online_requests,
)

register = template.Library()


@register.filter
def has_active_unit_assignment(user):
    """Show unit inbox and registers only when the user has an active unit."""
    return active_staff_assignments(user).exists()


@register.filter
def can_access_online_requests(user):
    """Show the lawyer-request menu only to authorized Secretariat staff."""
    return user_can_access_online_requests(user)
