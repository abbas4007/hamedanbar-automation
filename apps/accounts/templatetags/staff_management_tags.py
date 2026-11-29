from django import template

from apps.accounts.managers import MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import StaffMembership

register = template.Library()


@register.filter
def can_manage_online_request_templates(user):
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return False
    if not user.groups.filter(name=MANAGERS_GROUP_NAME).exists():
        return False
    return StaffMembership.objects.filter(
        user=user,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
        association__is_active=True,
    ).exists()
