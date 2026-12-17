from django import template
from apps.secretariat.pwa_models import StaffDeliveryNotification

register = template.Library()


@register.simple_tag
def staff_delivery_notification_summary(user):
    if not getattr(user, "is_authenticated", False):
        return {"unread_count": 0, "items": []}
    queryset = StaffDeliveryNotification.objects.filter(recipient_id=user.pk)
    return {
        "unread_count": queryset.filter(read_at__isnull=True).count(),
        "items": list(queryset.select_related("delivery")[:6]),
    }
