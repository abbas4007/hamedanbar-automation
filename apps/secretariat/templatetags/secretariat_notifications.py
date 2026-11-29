from django import template
from django.db.models import F

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.organizations.models import StaffMembership, UnitAssignment
from apps.members.models import MemberProfile

from apps.secretariat.notification_models import SecretariatNotification

register = template.Library()


@register.simple_tag
def secretariat_notification_summary(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return {"unread_count": 0, "items": []}

    if MemberProfile.objects.filter(user_id=user.pk).exists():
        return {"unread_count": 0, "items": []}

    if not user.groups.filter(
        name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
    ).exists():
        return {"unread_count": 0, "items": []}

    association_ids = UnitAssignment.objects.filter(
        membership__user_id=user.pk,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__user__is_active=True,
        membership__association_id=F("unit__association_id"),
        is_active=True,
        ended_at__isnull=True,
        unit__code__iexact="secretariat",
        unit__association_id__in=StaffMembership.objects.filter(
            user_id=user.pk,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            association__is_active=True,
        ).values_list("association_id", flat=True),
        unit__is_active=True,
        unit__association__is_active=True,
    ).values_list("unit__association_id", flat=True)

    queryset = SecretariatNotification.objects.filter(
        recipient_id=user.pk,
        online_request__association_id__in=association_ids,
    ).select_related("online_request")
    return {
        "unread_count": queryset.filter(read_at__isnull=True).count(),
        "items": list(queryset.order_by("-created_at", "-pk")[:5]),
    }
