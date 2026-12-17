"""Notifications for online-request workflow events."""
from __future__ import annotations

from django.apps import apps
from django.utils import timezone

from apps.accounts.managers import (
    EMPLOYEES_GROUP_NAME,
    MANAGERS_GROUP_NAME,
)
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.appointment_models import OrganizationalAppointment, OrganizationalPosition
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
    OnlineRequestEvent.Type.ROUTED: (
        SecretariatNotification.Kind.ROUTED_TO_UNIT,
        "درخواست به واحد شما ارجاع شد",
        "یک درخواست آنلاین برای رسیدگی به واحد شما ارجاع شده است.",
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
    """Return active staff leaders, honoring modern appointment history.

    The legacy leadership table is a compatibility source only for a role that
    has no appointment history in this association. This prevents ended or
    copied legacy rows from reviving access/notifications after an appointment
    has been terminated. This staff notification channel intentionally excludes
    professional-member appointees; they use their role-scoped workflow access.
    """
    today = timezone.localdate()
    role_codes = (
        AssociationLeadershipAssignment.Role.PRESIDENT,
        AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
    )
    history_roles = set(
        OrganizationalAppointment.objects.filter(
            association_id=association_id,
            unit__isnull=True,
            position__scope=OrganizationalPosition.Scope.ASSOCIATION,
            position__code__in=role_codes,
        ).values_list("position__code", flat=True).distinct()
    )

    active_pairs = set(
        OrganizationalAppointment.objects.filter(
            association_id=association_id,
            unit__isnull=True,
            position__scope=OrganizationalPosition.Scope.ASSOCIATION,
            position__code__in=role_codes,
            position__is_active=True,
            position__allow_staff=True,
            started_at__lte=today,
            ended_at__isnull=True,
            staff_membership__association_id=association_id,
            staff_membership__status=StaffMembership.Status.ACTIVE,
            staff_membership__ended_at__isnull=True,
            staff_membership__user__is_active=True,
            staff_membership__user__member_profile__isnull=True,
            association__is_active=True,
        ).values_list("position__code", "staff_membership__user_id")
    )

    legacy_pairs = AssociationLeadershipAssignment.objects.filter(
        association_id=association_id,
        role__in=role_codes,
        started_at__lte=today,
        ended_at__isnull=True,
        membership__status=StaffMembership.Status.ACTIVE,
        membership__ended_at__isnull=True,
        membership__user__is_active=True,
        membership__user__member_profile__isnull=True,
        association__is_active=True,
    ).values_list("role", "membership__user_id").distinct()

    for role_code, user_id in legacy_pairs:
        if role_code not in history_roles:
            active_pairs.add((role_code, user_id))

    return {user_id for _role_code, user_id in active_pairs if user_id}


def _active_routed_unit_staff_ids(online_request):
    """Return active staff assigned to the destination unit of a routed request."""
    if not online_request.current_unit_id:
        return set()
    return set(
        UnitAssignment.objects.filter(
            unit_id=online_request.current_unit_id,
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
            unit__is_active=True,
            unit__association__is_active=True,
        )
        .exclude(membership__user__member_profile__isnull=False)
        .values_list("membership__user_id", flat=True)
        .distinct()
    )


def notify_secretariat_online_request_event(event) -> int:
    """Notify the assigned receptionist or the staff of the destination unit.

    When no eligible recipient exists, notify the association President and
    Internal Manager so the request remains visible for monitoring.
    """
    config = _EVENT_CONFIG.get(event.event_type)
    if config is None:
        return 0

    online_request = event.online_request
    association_id = online_request.association_id

    if not association_id:
        return 0

    kind, title, message = config

    if event.event_type == OnlineRequestEvent.Type.ROUTED:
        # Role-based routing targets the exact holder, including a professional
        # President. Do not broadcast confidential requests to the whole unit.
        if online_request.routed_to_user_id:
            kind = SecretariatNotification.Kind.ACTION_REQUIRED
            from django.contrib.auth import get_user_model
            recipient_ids = set(
                get_user_model().objects.filter(
                    pk=online_request.routed_to_user_id,
                    is_active=True,
                ).values_list("pk", flat=True)
            )
            if online_request.routed_to_appointment_id:
                title = "درخواست به شما، به‌عنوان رئیس کانون، ارجاع شد"
                message = "یک درخواست آنلاین برای بررسی و صدور دستور به شما ارجاع شده است."
            else:
                title = "درخواست به شما ارجاع شد"
                message = "یک درخواست آنلاین به‌صورت مستقیم برای اقدام به شما واگذار شده است."
        else:
            recipient_ids = _active_routed_unit_staff_ids(online_request)
    else:
        recipient_ids = _active_receptionist_ids(online_request)

    # Leadership receives fallback notifications when there is no active
    # receptionist or destination-unit employee to receive the event.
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

# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
