"""Create staff notifications when members submit or correct an online request."""
from __future__ import annotations

from django.db.models.signals import post_save

from .notification_services import notify_secretariat_online_request_event
from .online_request_models import OnlineRequestEvent


_DISPATCH_UID = "apps.secretariat.notify_staff_online_request_event"


def _online_request_event_saved(sender, instance, created, **kwargs):
    if not created:
        return
    if instance.event_type not in (
        OnlineRequestEvent.Type.SUBMITTED,
        OnlineRequestEvent.Type.CORRECTION_SUBMITTED,
    ):
        return
    notify_secretariat_online_request_event(instance)


post_save.connect(
    _online_request_event_saved,
    sender=OnlineRequestEvent,
    weak=False,
    dispatch_uid=_DISPATCH_UID,
)
