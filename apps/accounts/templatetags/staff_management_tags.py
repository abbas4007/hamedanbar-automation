from django import template

from apps.accounts.managers import MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import StaffMembership

register = template.Library()


@register.filter
def can_manage_online_request_templates(user):
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_superuser", False)
    )

# Keep this permission list in sync with staff_management_home() access guard.
_STAFF_MANAGEMENT_MENU_PERMISSIONS = (
    "accounts.view_user",
    "members.view_memberprofile",
    "organizations.view_association",
    "organizations.add_association",
    "organizations.change_association",
    "organizations.view_organizationalunit",
    "organizations.add_organizationalunit",
    "organizations.change_organizationalunit",
    "organizations.view_staffmembership",
    "organizations.change_staffmembership",
    "organizations.view_unitassignment",
    "organizations.view_organizationalposition",
    "organizations.view_organizational_appointments",
    "organizations.view_organizational_appointment_history",
    "organizations.assign_organizational_appointments",
    "organizations.end_organizational_appointments",
    "organizations.manage_organizational_positions",
    "organizations.add_staffmembership",
    "organizations.add_unitassignment",
    "secretariat.view_onlinerequestreceptionsetting",
    "secretariat.add_onlinerequestreceptionsetting",
    "secretariat.change_onlinerequestreceptionsetting",
    "auditlog.view_auditlog_sensitive",
    "secretariat.view_letter",
)


@register.filter
def can_access_staff_management_menu(user):
    """Show the unified management link only when its view would allow access."""
    if not (
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
    ):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return any(
        user.has_perm(permission)
        for permission in _STAFF_MANAGEMENT_MENU_PERMISSIONS
    )

