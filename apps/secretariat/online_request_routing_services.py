from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.organizations.models import OrganizationalUnit, UnitAssignment
from apps.organizations.permissions import has_active_unit_role

from .online_request_models import OnlineRequest, OnlineRequestEvent
from .access import can_process_online_request, can_process_routed_online_request


@transaction.atomic
def route_online_request_to_unit(
    *, request_id, recipient_unit_id, actor, internal_note="", request=None
):
    """Route an online request directly to an organizational unit.

    This workflow is independent of Letter/Delivery. The original request and
    its attachments stay intact; every routing operation is appended to the
    immutable OnlineRequestEvent history.
    """
    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association", "current_unit")
        .get(pk=request_id)
    )
    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        raise ValidationError("فقط درخواستِ در حال بررسی قابل ارجاع است.")
    if online_request.registered_letter_id:
        raise ValidationError("این درخواست قبلاً به‌صورت مستقل در دفتر نامه‌ها ثبت شده است.")

    source_unit = online_request.current_unit
    if source_unit is None:
        if not can_process_online_request(actor, online_request):
            raise PermissionDenied("فقط مسئول پذیرشِ تخصیص‌یافته مجاز به ارجاع اولیه درخواست است.")
        previous_assignee_id = online_request.assigned_to_id
        if previous_assignee_id != actor.pk:
            raise PermissionDenied("این درخواست به شما تخصیص داده نشده است.")
    else:
        if not can_process_routed_online_request(actor, online_request):
            raise PermissionDenied("به واحد فعلی درخواست دسترسی ندارید.")
        if not has_active_unit_role(actor, source_unit, UnitAssignment.Role.UNIT_MANAGER):
            raise PermissionDenied("ارجاع مجدد فقط توسط مسئول واحد فعلی مجاز است.")
        previous_assignee_id = None

    try:
        target_unit = (
            OrganizationalUnit.objects.select_for_update(of=("self",))
            .select_related("association", "parent")
            .get(
                pk=recipient_unit_id,
                association_id=online_request.association_id,
                association__is_active=True,
                is_active=True,
                is_routable=True,
            )
        )
    except (OrganizationalUnit.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("واحد مقصد معتبر، فعال و قابل ارجاع نیست.") from exc

    if source_unit and target_unit.pk == source_unit.pk:
        raise ValidationError("ارجاع درخواست به همان واحد فعلی مجاز نیست.")

    ancestor = target_unit.parent
    visited = {target_unit.pk}
    while ancestor is not None:
        if ancestor.pk in visited:
            raise ValidationError("ساختار واحدهای سازمانی دارای چرخه است.")
        visited.add(ancestor.pk)
        if ancestor.association_id != online_request.association_id:
            raise ValidationError("واحد بالادستی مقصد متعلق به همین کانون نیست.")
        if not ancestor.is_active:
            raise ValidationError("واحد مقصد زیرمجموعه یک واحد غیرفعال است.")
        ancestor = ancestor.parent
    if source_unit is None and (target_unit.code or "").casefold() == "secretariat":
        raise ValidationError("درخواستِ بررسی‌شده باید به واحدی غیر از دبیرخانه ارجاع شود.")

    note = (internal_note or "").strip()
    if len(note) > 500:
        raise ValidationError({"internal_note": "توضیح ارجاع نمی‌تواند بیش از ۵۰۰ نویسه باشد."})

    now = timezone.now()
    source_unit_id = source_unit.pk if source_unit else None
    online_request.current_unit = target_unit
    online_request.current_unit_assigned_at = now
    online_request.assigned_to = None
    online_request.assigned_at = None
    online_request.save(update_fields=(
        "current_unit", "current_unit_assigned_at", "assigned_to", "assigned_at", "updated_at"
    ))

    source_label = source_unit.name if source_unit else "پذیرش دبیرخانه"
    description = note or f"درخواست از {source_label} به {target_unit.name} ارجاع شد."
    OnlineRequestEvent.objects.create(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.ROUTED,
        actor=actor,
        description=description[:500],
        ip_address=(request.META.get("REMOTE_ADDR") if request else None) or None,
        user_agent=((request.META.get("HTTP_USER_AGENT", "") if request else "") or "")[:500],
        metadata={
            "source_unit_id": source_unit_id,
            "source_unit_name": source_label,
            "recipient_unit_id": target_unit.pk,
            "recipient_unit_name": target_unit.name,
            "previous_receptionist_id": previous_assignee_id,
        },
    )
    return online_request


# HMB_ONLINE_REQUEST_ROLE_ROUTING_V1
@transaction.atomic
def route_online_request_to_unit_for_recipient(
    *, request_id, recipient_assignment_id, actor, internal_note="", request=None
):
    """Route to one active employee assignment in one active organizational unit."""
    from django.core.exceptions import PermissionDenied, ValidationError
    from django.db import transaction
    from django.utils import timezone
    from apps.organizations.models import StaffMembership, UnitAssignment, OrganizationalUnit
    from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
    from apps.members.models import MemberProfile
    from .online_request_models import OnlineRequest, OnlineRequestEvent
    from .access import can_process_online_request, can_process_routed_online_request, has_active_unit_role

    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association", "current_unit", "member_profile")
        .get(pk=request_id)
    )
    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        raise ValidationError("فقط درخواستِ در حال بررسی قابل ارجاع است.")
    if online_request.registered_letter_id:
        raise ValidationError("این درخواست قبلاً به‌صورت مستقل در دفتر نامه‌ها ثبت شده است.")

    source_unit = online_request.current_unit
    if online_request.routed_to_appointment_id:
        if not can_process_routed_online_request(actor, online_request):
            raise PermissionDenied("فقط رئیس منصوب فعلی می‌تواند این ارجاع را تغییر دهد.")
        source_label = "ریاست کانون"
        previous_assignee_id = online_request.routed_to_user_id
    elif source_unit is None:
        if not can_process_online_request(actor, online_request):
            raise PermissionDenied("فقط مسئول پذیرشِ تخصیص‌یافته مجاز به ارجاع اولیه درخواست است.")
        if online_request.assigned_to_id != actor.pk:
            raise PermissionDenied("این درخواست به شما تخصیص داده نشده است.")
        source_label = "پذیرش دبیرخانه"
        previous_assignee_id = online_request.assigned_to_id
    else:
        if not can_process_routed_online_request(actor, online_request):
            raise PermissionDenied("به واحد فعلی درخواست دسترسی ندارید.")
        if not has_active_unit_role(actor, source_unit, UnitAssignment.Role.UNIT_MANAGER):
            raise PermissionDenied("ارجاع مجدد فقط توسط مسئول واحد فعلی مجاز است.")
        source_label = source_unit.name
        previous_assignee_id = online_request.routed_to_user_id

    try:
        target_assignment = (
            UnitAssignment.objects.select_for_update()
            .select_related("unit", "membership__user")
            .get(
                pk=recipient_assignment_id,
                membership__association_id=online_request.association_id,
                membership__status=StaffMembership.Status.ACTIVE,
                membership__ended_at__isnull=True,
                membership__user__is_active=True,
                is_active=True,
                ended_at__isnull=True,
                unit__association_id=online_request.association_id,
                unit__association__is_active=True,
                unit__is_active=True,
                unit__is_routable=True,
            )
        )
    except (UnitAssignment.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("سمت یا کارمند مقصد دیگر فعال و معتبر نیست.") from exc

    if (
        not target_assignment.membership.user.groups.filter(
            name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)
        ).exists()
        or MemberProfile.objects.filter(user_id=target_assignment.membership.user_id).exists()
    ):
        raise ValidationError("مقصد ارجاع باید حساب فعال کارمندی باشد، نه حساب وکیل یا کارآموز.")

    target_unit = target_assignment.unit
    if source_unit and target_unit.pk == source_unit.pk:
        raise ValidationError("ارجاع درخواست به همان واحد فعلی مجاز نیست.")
    if target_assignment.membership.user_id == online_request.member_profile.user_id:
        raise ValidationError("ارجاع درخواست به ثبت‌کننده همان درخواست مجاز نیست.")

    ancestor = target_unit.parent
    visited = {target_unit.pk}
    while ancestor is not None:
        if ancestor.pk in visited:
            raise ValidationError("ساختار واحدهای سازمانی دارای چرخه است.")
        visited.add(ancestor.pk)
        if ancestor.association_id != online_request.association_id or not ancestor.is_active:
            raise ValidationError("واحد مقصد زیرمجموعه معتبر و فعالی ندارد.")
        ancestor = ancestor.parent

    note = (internal_note or "").strip()
    if len(note) > 500:
        raise ValidationError({"internal_note": "توضیح ارجاع نمی‌تواند بیش از ۵۰۰ نویسه باشد."})

    now = timezone.now()
    source_unit_id = source_unit.pk if source_unit else None
    # HMB_ONLINE_REQUEST_RETURN_TARGET_V1
    online_request.return_to_user = actor
    if online_request.routed_to_appointment_id:
        online_request.return_to_appointment = online_request.routed_to_appointment
        online_request.return_to_unit = None
    elif source_unit is not None:
        online_request.return_to_appointment = None
        online_request.return_to_unit = source_unit
    else:
        online_request.return_to_appointment = None
        online_request.return_to_unit = None
    online_request.current_unit = target_unit
    online_request.current_unit_assigned_at = now
    online_request.assigned_to = None
    online_request.assigned_at = None
    online_request.routed_to_user = target_assignment.membership.user
    online_request.routed_to_appointment = None
    online_request.save(update_fields=(
        "current_unit", "current_unit_assigned_at", "assigned_to", "assigned_at",
        "routed_to_user", "routed_to_appointment", "return_to_user",
        "return_to_appointment", "return_to_unit", "updated_at"
    ))

    title = (target_assignment.title or target_assignment.get_role_display()).strip()
    recipient_name = target_assignment.membership.user.get_full_name().strip() or target_assignment.membership.user.get_username()
    description = note or f"درخواست از {source_label} به {title} ({recipient_name}) در واحد {target_unit.name} ارجاع شد."
    OnlineRequestEvent.objects.create(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.ROUTED,
        actor=actor,
        description=description[:500],
        ip_address=(request.META.get("REMOTE_ADDR") if request else None) or None,
        user_agent=((request.META.get("HTTP_USER_AGENT", "") if request else "") or "")[:500],
        metadata={
            "source_unit_id": source_unit_id,
            "source_unit_name": source_label,
            "recipient_type": "unit_employee",
            "recipient_unit_id": target_unit.pk,
            "recipient_unit_name": target_unit.name,
            "recipient_assignment_id": target_assignment.pk,
            "recipient_role": title,
            "recipient_user_id": target_assignment.membership.user_id,
            "previous_assignee_id": previous_assignee_id,
        },
    )
    return online_request


@transaction.atomic
def route_online_request_to_president(
    *, request_id, president_appointment_id, actor, internal_note="", request=None
):
    """Route an online request to the active professional President appointment."""
    from django.core.exceptions import PermissionDenied, ValidationError
    from django.db import transaction
    from django.utils import timezone
    from apps.members.models import MemberProfile
    from apps.organizations.appointment_models import OrganizationalAppointment
    from apps.organizations.appointment_permissions import active_organizational_appointments
    from apps.organizations.models import UnitAssignment
    from .online_request_models import OnlineRequest, OnlineRequestEvent
    from .access import can_process_online_request, can_process_routed_online_request, has_active_unit_role

    online_request = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .select_related("association", "current_unit", "member_profile")
        .get(pk=request_id)
    )
    if online_request.status != OnlineRequest.Status.IN_REVIEW:
        raise ValidationError("فقط درخواستِ در حال بررسی قابل ارجاع است.")
    if online_request.registered_letter_id:
        raise ValidationError("این درخواست قبلاً به‌صورت مستقل در دفتر نامه‌ها ثبت شده است.")

    source_unit = online_request.current_unit
    if online_request.routed_to_appointment_id:
        if not can_process_routed_online_request(actor, online_request):
            raise PermissionDenied("فقط رئیس منصوب فعلی می‌تواند این ارجاع را تغییر دهد.")
        source_label = "ریاست کانون"
        previous_assignee_id = online_request.routed_to_user_id
    elif source_unit is None:
        if not can_process_online_request(actor, online_request):
            raise PermissionDenied("فقط مسئول پذیرشِ تخصیص‌یافته مجاز به ارجاع اولیه درخواست است.")
        if online_request.assigned_to_id != actor.pk:
            raise PermissionDenied("این درخواست به شما تخصیص داده نشده است.")
        source_label = "پذیرش دبیرخانه"
        previous_assignee_id = online_request.assigned_to_id
    else:
        if not can_process_routed_online_request(actor, online_request):
            raise PermissionDenied("به واحد فعلی درخواست دسترسی ندارید.")
        if not has_active_unit_role(actor, source_unit, UnitAssignment.Role.UNIT_MANAGER):
            raise PermissionDenied("ارجاع مجدد فقط توسط مسئول واحد فعلی مجاز است.")
        source_label = source_unit.name
        previous_assignee_id = online_request.routed_to_user_id

    try:
        appointment = (
            OrganizationalAppointment.objects.select_for_update()
            .select_related("association", "position", "member_association_membership__member_profile__user")
            .get(
                pk=president_appointment_id,
                association_id=online_request.association_id,
                position__code__iexact="president",
                position__is_active=True,
                ended_at__isnull=True,
                started_at__lte=timezone.localdate(),
                unit__isnull=True,
                member_association_membership__isnull=False,
                member_association_membership__ended_at__isnull=True,
                member_association_membership__association_id=online_request.association_id,
                member_association_membership__member_profile__membership_status="active",
                member_association_membership__member_profile__user__is_active=True,
            )
        )
    except (OrganizationalAppointment.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("انتصاب فعال رئیس کانون برای این کانون پیدا نشد.") from exc

    president_user = appointment.member_association_membership.member_profile.user
    valid_appointments = active_organizational_appointments(
        president_user,
        association=online_request.association_id,
        position_code="president",
    )
    if not any(item.pk == appointment.pk for item in valid_appointments):
        raise ValidationError("انتصاب ریاست معتبر یا فعال نیست.")
    if president_user.pk == online_request.member_profile.user_id:
        raise ValidationError("رئیس کانون نمی‌تواند درخواست شخصی خودش را دریافت کند.")
    if online_request.routed_to_appointment_id == appointment.pk:
        raise ValidationError("این درخواست هم‌اکنون به همین رئیس ارجاع شده است.")

    note = (internal_note or "").strip()
    if len(note) > 500:
        raise ValidationError({"internal_note": "توضیح ارجاع نمی‌تواند بیش از ۵۰۰ نویسه باشد."})

    source_unit_id = source_unit.pk if source_unit else None
    # HMB_ONLINE_REQUEST_RETURN_TARGET_V1
    online_request.return_to_user = None
    online_request.return_to_appointment = None
    online_request.return_to_unit = None
    online_request.current_unit = None
    online_request.current_unit_assigned_at = None
    online_request.assigned_to = None
    online_request.assigned_at = None
    online_request.routed_to_user = president_user
    online_request.routed_to_appointment = appointment
    online_request.save(update_fields=(
        "current_unit", "current_unit_assigned_at", "assigned_to", "assigned_at",
        "routed_to_user", "routed_to_appointment", "return_to_user",
        "return_to_appointment", "return_to_unit", "updated_at"
    ))

    president_name = president_user.get_full_name().strip() or president_user.get_username()
    description = note or f"درخواست از {source_label} به رئیس کانون ({president_name}) ارجاع شد."
    OnlineRequestEvent.objects.create(
        online_request=online_request,
        event_type=OnlineRequestEvent.Type.ROUTED,
        actor=actor,
        description=description[:500],
        ip_address=(request.META.get("REMOTE_ADDR") if request else None) or None,
        user_agent=((request.META.get("HTTP_USER_AGENT", "") if request else "") or "")[:500],
        metadata={
            "source_unit_id": source_unit_id,
            "source_unit_name": source_label,
            "recipient_type": "president",
            "recipient_appointment_id": appointment.pk,
            "recipient_position_code": "president",
            "recipient_position_title": appointment.position_title_snapshot or appointment.position.title,
            "recipient_user_id": president_user.pk,
            "previous_assignee_id": previous_assignee_id,
        },
    )
    return online_request



# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
