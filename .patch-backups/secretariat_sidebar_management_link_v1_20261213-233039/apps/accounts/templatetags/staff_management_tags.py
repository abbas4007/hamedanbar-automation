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
