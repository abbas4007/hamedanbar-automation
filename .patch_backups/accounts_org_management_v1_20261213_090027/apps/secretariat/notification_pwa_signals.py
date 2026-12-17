from __future__ import annotations

from django.db.models.signals import post_save

from apps.members.notification_models import MemberNotification

from .models import DeliveryEvent
from .notification_models import SecretariatNotification
from .online_request_models import OnlineRequestEvent
from .notification_services import notify_secretariat_online_request_event
from .pwa_models import StaffDeliveryNotification
from .pwa_notifications import (
    notify_delivery_event,
    push_target_for_member_notification,
    push_target_for_secretariat_notification,
    push_target_for_staff_delivery_notification,
)
from .pwa_services import create_push_outbox


def _delivery_event_created(sender, instance, created, **kwargs):
    if created:
        notify_delivery_event(instance)


def _member_notification_created(sender, instance, created, **kwargs):
    if not created:
        return
    create_push_outbox(
        source_key=f"member-notification:{instance.pk}",
        recipient=instance.recipient,
        title=instance.title,
        body="برای مشاهده امن جزئیات، وارد سامانه شوید.",
        target_url=push_target_for_member_notification(instance),
    )


def _secretariat_notification_created(sender, instance, created, **kwargs):
    if not created:
        return
    create_push_outbox(
        source_key=f"secretariat-notification:{instance.pk}",
        recipient=instance.recipient,
        title=instance.title,
        body="یک رویداد مرتبط با درخواست شما ثبت شده است.",
        target_url=push_target_for_secretariat_notification(instance),
    )


def _staff_delivery_notification_created(sender, instance, created, **kwargs):
    if not created:
        return
    create_push_outbox(
        source_key=f"staff-delivery-notification:{instance.pk}",
        recipient=instance.recipient,
        title=instance.title,
        body="یک رویداد جدید در کارتابل شما ثبت شده است.",
        target_url=push_target_for_staff_delivery_notification(instance),
    )


def _assigned_online_request_event(sender, instance, created, **kwargs):
    if not created:
        return
    if instance.event_type not in (
        OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
        OnlineRequestEvent.Type.ASSIGNED,
        OnlineRequestEvent.Type.REASSIGNED,
        OnlineRequestEvent.Type.ROUTED,
    ):
        return
    # The existing notification service already resolves the active
    # receptionist and leadership fallback. Its own event policy remains
    # authoritative; this signal closes the assignment/reassignment gap.
    notify_secretariat_online_request_event(instance)


post_save.connect(
    _assigned_online_request_event,
    sender=OnlineRequestEvent,
    weak=False,
    dispatch_uid="secretariat.pwa.online_request_assigned_notification.v1",
)
post_save.connect(
    _delivery_event_created,
    sender=DeliveryEvent,
    weak=False,
    dispatch_uid="secretariat.pwa.delivery_event_notification.v1",
)
post_save.connect(
    _member_notification_created,
    sender=MemberNotification,
    weak=False,
    dispatch_uid="secretariat.pwa.member_notification_push.v1",
)
post_save.connect(
    _secretariat_notification_created,
    sender=SecretariatNotification,
    weak=False,
    dispatch_uid="secretariat.pwa.secretariat_notification_push.v1",
)
post_save.connect(
    _staff_delivery_notification_created,
    sender=StaffDeliveryNotification,
    weak=False,
    dispatch_uid="secretariat.pwa.staff_delivery_notification_push.v1",
)
