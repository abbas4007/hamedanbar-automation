"""Notifications for online-request workflow events."""
from __future__ import annotations

from django.apps import apps
from django.utils import timezone

from apps.accounts.managers import (
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import StaffMembership, UnitAssignment

from .notification_models import SecretariatNotification
from .online_request_models import OnlineRequestEvent


_EVENT_CONFIG = {
    OnlineRequestEvent.Type.SUBMITTED: (
        SecretariatNotification.Kind.REQUEST_SUBMITTED,
        "درخواست آنلاین جدید ثبت شد",
        "یک درخواست آنلاین جدید از طرف وکیل ارسال شده است.",
    ),
    OnlineRequestEvent.Type.CORRECTION_SUBMITTED: (
        SecretariatNotification.Kind.CORRECTION_SUBMITTED,
        "پاسخ رفع نقص دریافت شد",
        "وکیل پاسخ رفع نقص را ارسال کرده است.",
    ),
    OnlineRequestEvent.Type.ASSIGNED: (
        SecretariatNotification.Kind.REQUEST_SUBMITTED,
        "درخواست جدید به شما تخصیص یافت",
        "یک درخواست آنلاین برای بررسی به شما تخصیص داده شده است.",
    ),
    OnlineRequestEvent.Type.REASSIGNED: (
        SecretariatNotification.Kind.REQUEST_SUBMITTED,
        "درخواست به شما منتقل شد",
        "مسئول رسیدگی به این درخواست تغییر کرده و درخواست به شما منتقل شده است.",
    ),
}


# HMB_PWA_ASSIGNMENT_PENDING_V1
_EVENT_CONFIG.setdefault(
    OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
    (
        SecretariatNotification.Kind.REQUEST_SUBMITTED,
        "درخواست در انتظار تعیین مسئول پذیرش است",
        "برای این درخواست مسئول پذیرش فعالی تعیین نشده است؛ لطفاً وضعیت تخصیص را بررسی کنید.",
    ),
)


def _active_receptionist_ids(online_request):
    """Return the assigned receptionist only if their staff assignment is active."""
    user_id = online_request.assigned_to_id
    if not user_id:
        return set()

    valid_assignment = UnitAssignment.objects.filter(
        membership__user_id=user_id,
        membership__association_id=online_request.association_id,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__user__is_active=True,
        membership__user__groups__name__in=(
            EMPLOYEES_GROUP_NAME,
            MANAGERS_GROUP_NAME,
        ),
        is_active=True,
        ended_at__isnull=True,
        unit__code__iexact="secretariat",
        unit__association_id=online_request.association_id,
        unit__is_active=True,
        unit__association__is_active=True,
    ).exists()

    if not valid_assignment:
        return set()

    # A lawyer account must not receive staff notifications merely because
    # it was accidentally added to a staff group.
    member_profile_model = apps.get_model("members", "MemberProfile")
    if member_profile_model.objects.filter(user_id=user_id).exists():
        return set()

    return {user_id}


def _leadership_recipient_ids(association_id):
    """Return active President and Internal Manager accounts of one association."""
    today = timezone.localdate()

    return set(
        AssociationLeadershipAssignment.objects.filter(
            association_id=association_id,
            role__in=(
                AssociationLeadershipAssignment.Role.PRESIDENT,
                AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
            ),
            started_at__lte=today,
            ended_at__isnull=True,
            membership__status=StaffMembership.Status.ACTIVE,
            membership__ended_at__isnull=True,
            membership__user__is_active=True,
            association__is_active=True,
        ).values_list("membership__user_id", flat=True).distinct()
    )


def notify_secretariat_online_request_event(event) -> int:
    """
    Notify the assigned receptionist.

    When no active receptionist exists, notify the association President
    and Internal Manager so the request remains visible for monitoring.
    """
    config = _EVENT_CONFIG.get(event.event_type)
    if config is None:
        return 0

    online_request = event.online_request
    association_id = online_request.association_id

    if not association_id:
        return 0

    kind, title, message = config

    recipient_ids = _active_receptionist_ids(online_request)

    # Leadership receives fallback notifications when there is no active
    # receptionist assigned to the request.
    if not recipient_ids:
        recipient_ids = _leadership_recipient_ids(association_id)

    reference_code = (online_request.reference_code or "").strip()
    subject = (online_request.subject or "").strip()

    details = []
    if reference_code:
        details.append(f"کد پیگیری: {reference_code}")
    if subject:
        details.append(f"موضوع: {subject}")

    rendered_message = message
    if details:
        rendered_message = f"{message} {' | '.join(details)}"

    created_count = 0

    for recipient_id in recipient_ids:
        if not recipient_id:
            continue

        dedupe_key = (
            f"secretariat-online-request:{online_request.pk}:"
            f"event:{event.pk}:recipient:{recipient_id}"
        )

        _, created = SecretariatNotification.objects.get_or_create(
            dedupe_key=dedupe_key,
            defaults={
                "recipient_id": recipient_id,
                "online_request": online_request,
                "event": event,
                "kind": kind,
                "title": title,
                "message": rendered_message[:500],
            },
        )

        created_count += int(created)

    return created_count
