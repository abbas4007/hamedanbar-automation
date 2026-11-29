from __future__ import annotations

from django.apps import apps

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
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
        "وکیل پاسخ رفع نقص را ارسال کرده و درخواست دوباره در صف دبیرخانه قرار گرفته است.",
    ),
}


def notify_secretariat_online_request_event(event) -> int:
    """Fan out one event to active staff assigned to that request's Secretariat.

    The event and notifications are stored in the same transaction. A unique
    (recipient, event) constraint plus a deterministic dedupe key makes signal
    retries safe.
    """
    config = _EVENT_CONFIG.get(event.event_type)
    if config is None:
        return 0

    online_request = event.online_request
    association_id = online_request.association_id
    if not association_id:
        return 0

    kind, title, message = config
    recipient_ids = (
        UnitAssignment.objects.filter(
            membership__association_id=association_id,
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
            unit__association_id=association_id,
            unit__is_active=True,
            unit__association__is_active=True,
        )
        .values_list("membership__user_id", flat=True)
        .distinct()
    )

    # Match the staff gate used by _require_active_staff: a profile-backed
    # lawyer account must never receive a Secretariat notification, even if
    # someone accidentally places it in a staff group.
    member_profile_model = apps.get_model("members", "MemberProfile")
    member_user_ids = set(
        member_profile_model.objects.filter(user_id__in=recipient_ids).values_list(
            "user_id", flat=True
        )
    )

    reference_code = (online_request.reference_code or "").strip()
    subject = (online_request.subject or "").strip()
    if reference_code and subject:
        rendered_message = f"{message} کد پیگیری: {reference_code} ـ موضوع: {subject}"
    elif reference_code:
        rendered_message = f"{message} کد پیگیری: {reference_code}"
    elif subject:
        rendered_message = f"{message} موضوع: {subject}"
    else:
        rendered_message = message

    created_count = 0
    for recipient_id in recipient_ids:
        if not recipient_id or recipient_id in member_user_ids:
            continue
        dedupe_key = (
            f"secretariat-online-request:{online_request.pk}:"
            f"event:{event.pk}:recipient:{recipient_id}"
        )
        _notification, created = SecretariatNotification.objects.get_or_create(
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
