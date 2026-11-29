from django import template

from apps.members.notification_models import MemberNotification

register = template.Library()


@register.simple_tag
def member_notification_summary(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return {"unread_count": 0, "items": []}

    queryset = MemberNotification.objects.filter(recipient_id=user.pk)
    return {
        "unread_count": queryset.filter(read_at__isnull=True).count(),
        "items": list(queryset.order_by("-created_at", "-pk")[:5]),
    }
