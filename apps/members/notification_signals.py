"""Connect direct Delivery creation to the member in-app notification outbox."""
from __future__ import annotations

from django.apps import apps
from django.db.models.signals import class_prepared, post_save

from .models import MemberProfile
from .notification_services import notify_new_member_delivery


_DISPATCH_UID = "apps.members.notify_direct_secretariat_delivery"


def _delivery_saved(sender, instance, created, **kwargs):
    if not created:
        return
    if not instance.recipient_user_id or instance.recipient_unit_id:
        return
    if not instance.parent_delivery_id:
        return

    parent = instance.parent_delivery
    if not parent.recipient_unit_id:
        return
    if (parent.recipient_unit.code or "").casefold() != "secretariat":
        return

    if instance.letter.status not in ("registered", "archived"):
        return

    # MemberProfile is the authoritative membership link in this project.
    # Do not hard-code a Group name here: lawyer-group labels may differ by setup.
    if not MemberProfile.objects.filter(
        user_id=instance.recipient_user_id,
        user__is_active=True,
    ).exists():
        return

    notify_new_member_delivery(instance)


def _connect_delivery_model(sender, **kwargs):
    if sender._meta.label_lower != "secretariat.delivery":
        return
    post_save.connect(
        _delivery_saved,
        sender=sender,
        weak=False,
        dispatch_uid=_DISPATCH_UID,
    )
    class_prepared.disconnect(_connect_delivery_model)


try:
    _delivery_model = apps.get_model("secretariat", "Delivery", require_ready=False)
except (LookupError, RuntimeError):
    _delivery_model = None

if _delivery_model is not None:
    post_save.connect(
        _delivery_saved,
        sender=_delivery_model,
        weak=False,
        dispatch_uid=_DISPATCH_UID,
    )
else:
    class_prepared.connect(_connect_delivery_model, weak=False)
