from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.members.models import MemberProfile
from apps.organizations.models import OrganizationalUnit, UnitAssignment
from apps.organizations.appointment_permissions import active_organizational_appointments

from .online_request_models import OnlineRequest, OnlineRequestAction, OnlineRequestEvent
from .online_request_services import _record_event


MAX_ACTION_BODY = 10000


def _clean_body(value, label="متن"):
    body = (value or "").strip()
    if len(body) < 10:
        raise ValidationError({"body": f"{label} باید حداقل ۱۰ نویسه باشد."})
    if len(body) > MAX_ACTION_BODY:
        raise ValidationError({"body": f"{label} نمی‌تواند بیش از {MAX_ACTION_BODY} نویسه باشد."})
    return body


def _require_open_request(online_request):
    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        raise ValidationError("فقط درخواستِ در حال بررسی قابل اقدام است.")
    if online_request.registered_letter_id:
        raise ValidationError("درخواست ثبت‌شده در دفتر نامه‌ها از این مسیر قابل تغییر نیست.")


def _require_assigned_president(actor, online_request):
    from .access import can_process_routed_online_request

    _require_open_request(online_request)
    if (
        not getattr(actor, "is_authenticated", False)
        or not getattr(actor, "is_active", False)
        or getattr(actor, "is_superuser", False)
        or not online_request.routed_to_appointment_id
        or online_request.routed_to_user_id != actor.pk
        or MemberProfile.objects.filter(user_id=actor.pk).exists() is False
        or not can_process_routed_online_request(actor, online_request)
    ):
        raise PermissionDenied("فقط رئیس منصوبی که همین درخواست به او ارجاع شده مجاز به این اقدام است.")

    appointments = active_organizational_appointments(
        actor,
        association=online_request.association_id,
        position_code="president",
    )
    appointment = next(
        (item for item in appointments if item.pk == online_request.routed_to_appointment_id),
        None,
    )
    if appointment is None:
        raise PermissionDenied("انتصاب ریاست دریافت‌کننده درخواست دیگر فعال نیست.")
    return appointment


def _require_assigned_employee(actor, online_request):
    from .access import can_process_routed_online_request, active_staff_assignments

    _require_open_request(online_request)
    if (
        not getattr(actor, "is_authenticated", False)
        or not getattr(actor, "is_active", False)
        or getattr(actor, "is_superuser", False)
        or MemberProfile.objects.filter(user_id=actor.pk).exists()
        or not online_request.current_unit_id
        or online_request.routed_to_user_id != actor.pk
        or not can_process_routed_online_request(actor, online_request)
    ):
        raise PermissionDenied("فقط کارمند مشخص‌شده در ارجاع فعال مجاز به ثبت گزارش است.")

    assignment = active_staff_assignments(actor).filter(
        unit_id=online_request.current_unit_id,
        unit__association_id=online_request.association_id,
    ).select_related("unit", "membership").first()
    if assignment is None:
        raise PermissionDenied("انتساب فعال به واحد مقصد ندارید.")
    return assignment


def _resolve_return_target(online_request):
    """Resolve the stored supervisor; support active rows created before this patch."""
    from django.contrib.auth import get_user_model
    from .access import active_online_request_reception_assignments, has_active_unit_role

    user = online_request.return_to_user
    unit = online_request.return_to_unit
    appointment = online_request.return_to_appointment

    if user is None:
        latest_route = online_request.events.filter(
            event_type=OnlineRequestEvent.Type.ROUTED,
        ).order_by("-occurred_at", "-pk").first()
        metadata = latest_route.metadata if latest_route and isinstance(latest_route.metadata, dict) else {}
        previous_id = metadata.get("previous_assignee_id") or metadata.get("previous_receptionist_id")
        if not previous_id:
            raise ValidationError("مقصد بازگشت گزارش در سابقه ارجاع مشخص نیست؛ درخواست را دوباره ارجاع دهید.")
        user = get_user_model().objects.filter(pk=previous_id, is_active=True).first()
        if user is None:
            raise ValidationError("مسئول قبلی دیگر حساب فعال ندارد.")
        source_unit_id = metadata.get("source_unit_id")
        source_label = str(metadata.get("source_unit_name") or "")
        if source_unit_id:
            unit = OrganizationalUnit.objects.filter(
                pk=source_unit_id,
                association_id=online_request.association_id,
                is_active=True,
            ).first()
            if unit is None:
                raise ValidationError("واحد مبدأ ارجاع دیگر فعال یا معتبر نیست.")
        elif source_label == "ریاست کانون":
            appointments = active_organizational_appointments(
                user,
                association=online_request.association_id,
                position_code="president",
            )
            appointment = appointments[0] if appointments else None
            if appointment is None:
                raise ValidationError("انتصاب رئیس قبلی برای بازگشت گزارش پیدا نشد.")
        online_request.return_to_user = user
        online_request.return_to_unit = unit
        online_request.return_to_appointment = appointment

    if not user.is_active:
        raise ValidationError("مسئول بازگشت گزارش غیرفعال است؛ مدیر کانون باید مقصد را تعیین کند.")

    if appointment is not None:
        appointments = active_organizational_appointments(
            user,
            association=online_request.association_id,
            position_code="president",
        )
        if not any(item.pk == appointment.pk for item in appointments):
            raise ValidationError("انتصاب ریاستِ مقصد بازگشت دیگر فعال نیست.")
        return user, None, appointment, "president"

    if unit is not None:
        if unit.association_id != online_request.association_id or not has_active_unit_role(
            user, unit, UnitAssignment.Role.UNIT_MANAGER
        ):
            raise ValidationError("مسئول مبدأ دیگر مدیر فعال آن واحد نیست؛ مدیر کانون باید مقصد را تعیین کند.")
        return user, unit, None, "unit_manager"

    if not active_online_request_reception_assignments(
        user,
        association_id=online_request.association_id,
    ).exists():
        raise ValidationError("مسئول پذیرش مبدأ دیگر انتساب فعال ندارد؛ درخواست را به مقصد فعال ارجاع دهید.")
    return user, None, None, "receptionist"


def _notify_action_recipient(*, online_request, event, recipient, title, body):
    from .notification_models import SecretariatNotification

    if not recipient or not recipient.is_active:
        return None
    dedupe_key = f"onreq-action:{online_request.pk}:event:{event.pk}:recipient:{recipient.pk}"
    notification, _created = SecretariatNotification.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={
            "recipient": recipient,
            "online_request": online_request,
            "event": event,
            "kind": SecretariatNotification.Kind.ACTION_RESPONSE,
            "title": title[:180],
            "message": body[:500],
        },
    )
    return notification


@transaction.atomic
def issue_online_request_instruction(
    *, request_id, actor, recipient_assignment_id, body, internal_note="", request=None
):
    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association", "member_profile", "routed_to_appointment")
        .get(pk=request_id)
    )
    appointment = _require_assigned_president(actor, online_request)
    instruction = _clean_body(body, "متن دستور")

    try:
        target_assignment = UnitAssignment.objects.select_related(
            "membership__user", "unit"
        ).get(
            pk=recipient_assignment_id,
            membership__association_id=online_request.association_id,
            membership__status="active",
            membership__ended_at__isnull=True,
            membership__user__is_active=True,
            is_active=True,
            ended_at__isnull=True,
            unit__association_id=online_request.association_id,
            unit__association__is_active=True,
            unit__is_active=True,
            unit__is_routable=True,
        )
    except (UnitAssignment.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("انتساب کارمند مقصد معتبر و فعال نیست.") from exc

    if target_assignment.membership.user_id == online_request.member_profile.user_id:
        raise ValidationError("ارجاع درخواست به ثبت‌کننده همان درخواست مجاز نیست.")

    from .online_request_routing_services import route_online_request_to_unit_for_recipient

    # The routing service records the return supervisor fields and revalidates
    # the exact active assignment while holding the request lock.
    route_online_request_to_unit_for_recipient(
        request_id=online_request.pk,
        recipient_assignment_id=target_assignment.pk,
        actor=actor,
        internal_note=(internal_note or instruction[:500]),
        request=request,
    )

    action = OnlineRequestAction.objects.create(
        online_request=online_request,
        action_type=OnlineRequestAction.Type.INSTRUCTION,
        actor=actor,
        actor_appointment=appointment,
        recipient_user=target_assignment.membership.user,
        recipient_assignment=target_assignment,
        body=instruction,
        metadata={"recipient_unit_id": target_assignment.unit_id},
    )
    _record_event(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.INSTRUCTION_ISSUED,
        actor=actor,
        description=instruction[:500],
        request=request,
        metadata={
            "action_id": action.pk,
            "recipient_user_id": target_assignment.membership.user_id,
            "recipient_assignment_id": target_assignment.pk,
            "recipient_unit_id": target_assignment.unit_id,
            "appointment_id": appointment.pk,
        },
    )
    return online_request


@transaction.atomic
def submit_online_request_employee_report(*, request_id, actor, body, request=None):
    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related(
            "association", "member_profile", "current_unit",
            "return_to_user", "return_to_unit", "return_to_appointment",
        )
        .get(pk=request_id)
    )
    assignment = _require_assigned_employee(actor, online_request)
    report = _clean_body(body, "گزارش اقدام")
    return_user, return_unit, return_appointment, return_kind = _resolve_return_target(online_request)

    instruction = (
        OnlineRequestAction.objects.filter(
            online_request=online_request,
            action_type=OnlineRequestAction.Type.INSTRUCTION,
            recipient_user=actor,
            responses__isnull=True,
        )
        .order_by("-occurred_at", "-pk")
        .first()
    )

    action = OnlineRequestAction.objects.create(
        online_request=online_request,
        action_type=OnlineRequestAction.Type.EMPLOYEE_REPORT,
        actor=actor,
        actor_assignment=assignment,
        recipient_user=return_user,
        recipient_appointment=return_appointment,
        parent_action=instruction,
        body=report,
        metadata={"return_kind": return_kind, "return_unit_id": return_unit.pk if return_unit else None},
    )

    now = timezone.now()
    if return_appointment is not None:
        online_request.current_unit = None
        online_request.current_unit_assigned_at = None
        online_request.assigned_to = None
        online_request.assigned_at = None
        online_request.routed_to_user = return_user
        online_request.routed_to_appointment = return_appointment
    elif return_unit is not None:
        online_request.current_unit = return_unit
        online_request.current_unit_assigned_at = now
        online_request.assigned_to = None
        online_request.assigned_at = None
        online_request.routed_to_user = return_user
        online_request.routed_to_appointment = None
    else:
        online_request.current_unit = None
        online_request.current_unit_assigned_at = None
        online_request.assigned_to = return_user
        online_request.assigned_at = now
        online_request.routed_to_user = None
        online_request.routed_to_appointment = None

    online_request.return_to_user = None
    online_request.return_to_unit = None
    online_request.return_to_appointment = None
    online_request.save(update_fields=(
        "current_unit", "current_unit_assigned_at", "assigned_to", "assigned_at",
        "routed_to_user", "routed_to_appointment", "return_to_user",
        "return_to_unit", "return_to_appointment", "updated_at",
    ))

    event = _record_event(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.REPORT_SUBMITTED,
        actor=actor,
        description=report[:500],
        request=request,
        metadata={
            "action_id": action.pk,
            "parent_action_id": instruction.pk if instruction else None,
            "returned_to_user_id": return_user.pk,
            "return_kind": return_kind,
        },
    )
    reference = (online_request.reference_code or "").strip()
    subject = (online_request.subject or "").strip()
    _notify_action_recipient(
        online_request=online_request,
        event=event,
        recipient=return_user,
        title="گزارش اقدام درخواست دریافت شد",
        body=" | ".join(part for part in (f"کد پیگیری: {reference}" if reference else "", f"موضوع: {subject}" if subject else "", report[:260]) if part),
    )
    return online_request


@transaction.atomic
def decide_online_request_as_president(*, request_id, actor, decision, body="", request=None):
    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association", "member_profile", "routed_to_appointment")
        .get(pk=request_id)
    )
    appointment = _require_assigned_president(actor, online_request)
    if decision not in OnlineRequestAction.Decision.values:
        raise ValidationError("نوع تصمیم انتخاب‌شده معتبر نیست.")

    note = (body or "").strip()
    minimums = {
        OnlineRequestAction.Decision.CLOSE: 5,
        OnlineRequestAction.Decision.REJECT: 5,
        OnlineRequestAction.Decision.RETURN_FOR_CORRECTION: 10,
    }
    minimum = minimums.get(decision, 0)
    if len(note) < minimum:
        raise ValidationError({"body": f"برای این تصمیم، توضیح حداقل {minimum} نویسه‌ای الزامی است."})
    if len(note) > 5000:
        raise ValidationError({"body": "توضیح تصمیم نمی‌تواند بیش از ۵۰۰۰ نویسه باشد."})

    action = OnlineRequestAction.objects.create(
        online_request=online_request,
        action_type=OnlineRequestAction.Type.PRESIDENT_DECISION,
        actor=actor,
        actor_appointment=appointment,
        decision=decision,
        body=note or "درخواست برای ثبت رسمی به دبیرخانه بازگردانده شد.",
        metadata={"previous_status": online_request.status},
    )

    now = timezone.now()
    online_request.current_unit = None
    online_request.current_unit_assigned_at = None
    online_request.assigned_to = None
    online_request.assigned_at = None
    online_request.routed_to_user = None
    online_request.routed_to_appointment = None
    online_request.return_to_user = None
    online_request.return_to_unit = None
    online_request.return_to_appointment = None

    if decision == OnlineRequestAction.Decision.SEND_TO_SECRETARIAT:
        online_request.save(update_fields=(
            "current_unit", "current_unit_assigned_at", "assigned_to", "assigned_at",
            "routed_to_user", "routed_to_appointment", "return_to_user",
            "return_to_unit", "return_to_appointment", "updated_at",
        ))
        from .online_request_assignment_services import assign_online_request_to_current_receptionist
        assign_online_request_to_current_receptionist(online_request, actor=actor)
        description = note or "رئیس کانون درخواست را برای ثبت رسمی به دبیرخانه ارجاع کرد."
        _record_event(
            online_request=online_request,
            event_type=OnlineRequestEvent.Type.PRESIDENT_DECISION,
            actor=actor,
            description=description,
            request=request,
            metadata={"action_id": action.pk, "decision": decision},
        )
        return online_request

    online_request.reviewed_by = actor
    online_request.reviewed_at = now
    online_request.decision_note = note

    if decision == OnlineRequestAction.Decision.CLOSE:
        online_request.status = OnlineRequest.Status.CLOSED
        event_type = OnlineRequestEvent.Type.CLOSED
        description = note
    elif decision == OnlineRequestAction.Decision.REJECT:
        online_request.status = OnlineRequest.Status.REJECTED
        event_type = OnlineRequestEvent.Type.REJECTED
        description = "درخواست توسط رئیس کانون رد نهایی شد."
    else:
        online_request.status = OnlineRequest.Status.RETURNED
        event_type = OnlineRequestEvent.Type.RETURNED
        description = note

    online_request.save(update_fields=(
        "status", "decision_note", "reviewed_by", "reviewed_at",
        "current_unit", "current_unit_assigned_at", "assigned_to", "assigned_at",
        "routed_to_user", "routed_to_appointment", "return_to_user",
        "return_to_unit", "return_to_appointment", "updated_at",
    ))

    decision_event = _record_event(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.PRESIDENT_DECISION,
        actor=actor,
        description=(note or description)[:500],
        request=request,
        metadata={"action_id": action.pk, "decision": decision},
    )
    if event_type != OnlineRequestEvent.Type.PRESIDENT_DECISION:
        terminal_event = _record_event(
            online_request=online_request,
            event_type=event_type,
            actor=actor,
            description=description[:500],
            request=request,
            metadata={"action_id": action.pk, "decision_event_id": decision_event.pk},
        )
    else:
        terminal_event = decision_event

    from apps.members.notification_services import notify_online_request_status
    notify_online_request_status(online_request, event=terminal_event)

    if decision == OnlineRequestAction.Decision.REJECT:
        from .online_request_rejection_sms_services import ensure_online_request_rejection_sms_outbox
        ensure_online_request_rejection_sms_outbox(online_request=online_request)
    elif decision == OnlineRequestAction.Decision.RETURN_FOR_CORRECTION:
        from .online_request_returned_sms_services import ensure_online_request_returned_sms_outbox
        ensure_online_request_returned_sms_outbox(online_request=online_request, event=terminal_event)

    return online_request


# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
