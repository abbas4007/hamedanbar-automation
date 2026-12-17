from __future__ import annotations

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from apps.members.models import MemberProfile
from apps.members.notification_models import MemberNotification
from apps.organizations.models import OrganizationalUnit, StaffMembership, UnitAssignment
from apps.organizations.leadership_models import AssociationLeadershipAssignment

from .models import DeliveryEvent
from .pwa_models import StaffDeliveryNotification

_EVENT_TITLES = {
    "created": "نامه جدید به کارتابل شما ارجاع شد",
    "registered": "نامه در دبیرخانه ثبت شد",
    "received": "نامه دریافت شد",
    "viewed": "نامه مشاهده شد",
    "attachment_downloaded": "پیوست نامه دریافت شد",
    "assigned": "نامه به کارمند تخصیص یافت",
    "forwarded": "نامه ارجاع مجدد شد",
    "in_progress": "رسیدگی به نامه آغاز شد",
    "completed": "رسیدگی به نامه خاتمه یافت",
    "returned": "نامه برای اصلاح عودت شد",
    "canceled": "ارجاع یا نامه لغو شد",
    "note_added": "توضیح جدید برای نامه ثبت شد",
    "content_updated": "محتوای نامه به‌روزرسانی شد",
}


def _active_unit_user_ids(unit_id, *, confidential=False):
    if not unit_id:
        return set()
    assignments = UnitAssignment.objects.filter(
        unit_id=unit_id,
        is_active=True,
        ended_at__isnull=True,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__user__is_active=True,
        unit__is_active=True,
        unit__association__is_active=True,
    )
    if confidential:
        # Confidential unit deliveries are visible to unit managers and the
        # association's active internal manager, not every employee in the unit.
        ids = set(assignments.filter(role=UnitAssignment.Role.UNIT_MANAGER).values_list(
            "membership__user_id", flat=True
        ).distinct())
        unit = OrganizationalUnit.objects.filter(pk=unit_id).only("association_id").first()
        if unit:
            today = timezone.localdate()
            ids.update(AssociationLeadershipAssignment.objects.filter(
                association_id=unit.association_id,
                role=AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
                started_at__lte=today,
                ended_at__isnull=True,
                membership__status=StaffMembership.Status.ACTIVE,
                membership__ended_at__isnull=True,
                membership__user__is_active=True,
                association__is_active=True,
            ).values_list("membership__user_id", flat=True).distinct())
    else:
        ids = set(assignments.values_list("membership__user_id", flat=True).distinct())
    if not ids:
        return set()
    member_ids = set(MemberProfile.objects.filter(user_id__in=ids).values_list("user_id", flat=True))
    return ids - member_ids


def notify_delivery_event(event):
    """Notify the people who own or currently handle the affected delivery."""
    delivery = event.delivery
    if not delivery:
        return 0

    recipient_ids = set()
    is_confidential = getattr(delivery.letter, "confidentiality", "") == "confidential"
    direct_user_id = delivery.recipient_user_id
    is_member_delivery = bool(
        direct_user_id and MemberProfile.objects.filter(user_id=direct_user_id).exists()
    )

    if delivery.recipient_unit_id:
        recipient_ids.update(_active_unit_user_ids(delivery.recipient_unit_id, confidential=is_confidential))
    elif direct_user_id and not is_member_delivery and event.event_type != "created":
        # Employee assignment emits both CREATED and ASSIGNED audit rows;
        # notify the assignee once, on the explicit ASSIGNED event.
        recipient_ids.add(direct_user_id)

    # The original sender should learn about subsequent progress (received,
    # viewed, returned, completed, forwarded, and other audit events).
    # A confidential route is limited to its authorized recipient scope.
    # Do not automatically add the sender unless they are already one of
    # the authorized unit/recipient users.
    if delivery.assigned_by_id and not is_confidential:
        recipient_ids.add(delivery.assigned_by_id)

    actor_id = event.actor_id
    if actor_id:
        recipient_ids.discard(actor_id)
    # Do not keep notifying former staff accounts after their association
    # membership has ended. The assignment/leadership records are authoritative.
    if recipient_ids:
        recipient_ids = set(StaffMembership.objects.filter(
            user_id__in=recipient_ids,
            association_id=delivery.letter.association_id,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            user__is_active=True,
            association__is_active=True,
        ).values_list("user_id", flat=True).distinct())
    else:
        recipient_ids = set()

    title = _EVENT_TITLES.get(event.event_type, "رویداد جدید در گردش نامه")
    message = "یک رویداد جدید برای نامه مرتبط با کارتابل شما ثبت شده است."
    created_count = 0

    for recipient_id in sorted(recipient_ids):
        # MemberNotification is the existing member-facing inbox; reuse its
        # existing delivery kind so no member-side migration is necessary.
        if MemberProfile.objects.filter(user_id=recipient_id).exists():
            continue
        key = f"delivery-event:{event.pk}:user:{recipient_id}"
        _, created = StaffDeliveryNotification.objects.get_or_create(
            dedupe_key=key,
            defaults={
                "recipient_id": recipient_id,
                "delivery_id": delivery.pk,
                "event_id": event.pk,
                "kind": event.event_type[:32],
                "title": title,
                "message": message,
            },
        )
        created_count += int(created)

    # Keep the existing member notification experience and notify the member
    # only about delivery changes caused by someone else, never their own view.
    if is_member_delivery and direct_user_id and direct_user_id != actor_id and event.event_type != "created":
        key = f"delivery-event:{event.pk}:member:{direct_user_id}"
        _, created = MemberNotification.objects.get_or_create(
            dedupe_key=key,
            defaults={
                "recipient_id": direct_user_id,
                "kind": MemberNotification.Kind.DELIVERY_RECEIVED,
                "title": title,
                "message": "وضعیت ابلاغ شما تغییر کرده است. برای مشاهده جزئیات وارد سامانه شوید.",
                "delivery_id": delivery.pk,
            },
        )
        created_count += int(created)

    return created_count


def _safe_notification_reverse(view_name, *, args=None):
    """Resolve an in-app notification URL without breaking notification creation.

    Some tests and management contexts use a restricted ROOT_URLCONF which does
    not mount every application namespace. Push is an optional delivery channel;
    it must never make the durable in-app notification fail to save. The root
    path is a safe same-origin fallback and the user still sees the notification
    in the in-app inbox.
    """
    try:
        return reverse(view_name, args=args)
    except NoReverseMatch:
        return "/"


def push_target_for_member_notification(notification):
    if notification.delivery_id or notification.online_request_id:
        return _safe_notification_reverse(
            "accounts:lawyer_notification_open",
            args=[notification.pk],
        )
    return "/"


def push_target_for_secretariat_notification(notification):
    return _safe_notification_reverse(
        "secretariat:online_request_notification_open",
        args=[notification.pk],
    )


def push_target_for_staff_delivery_notification(notification):
    return _safe_notification_reverse(
        "secretariat:staff_delivery_notification_open",
        args=[notification.pk],
    )
