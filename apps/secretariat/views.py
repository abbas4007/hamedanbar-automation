from pathlib import Path
from dataclasses import dataclass

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.members.utils import member_profile_search_q
from apps.organizations.models import (
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.organizations.permissions import has_active_unit_role
from apps.organizations.appointment_permissions import (
    active_unit_appointment_ids,
    has_active_unit_appointment,
)

from .forms import (
    AssignDeliveryForm,
    LetterContentUpdateForm,
    LetterDraftForm,
    LetterIntakeForm,
    OutgoingLetterIntakeForm,
    RegistrationForm,
    ReturnDeliveryForm,
    RouteDeliveryForm,
)
from .models import Delivery, Letter, LetterCancellation, OnlineRequest
from .rich_text import sanitize_rich_html
from .services import (
    assign_delivery_to_employee,
    complete_delivery,
    get_attachment_download_target,
    create_draft_letter,
    create_register_and_route_letter,
    mark_delivery_received,
    mark_delivery_viewed,
    record_attachment_download,
    register_letter,
    return_delivery,
    route_delivery_to_unit,
    start_delivery_work,
    upload_letter_attachments,
    update_letter_content,
    assign_delivery_to_employee,
    cancel_registered_letter,
    complete_delivery,
)
from .confidentiality import (
    can_view_confidential_delivery_content,
    filter_visible_content_deliveries,
    is_delivery_unit_manager,
)


def _active_memberships(user) :
    return StaffMembership.objects.filter(
        user = user,
        status = StaffMembership.Status.ACTIVE,
        ended_at__isnull = True,
        association__is_active = True,
    ).select_related("association")


def _active_assignments(user) :
    return UnitAssignment.objects.filter(
        membership__in = _active_memberships(user),
        is_active = True,
        ended_at__isnull = True,
        unit__is_active = True,
        unit__association__is_active = True,
    ).select_related("unit", "unit__association", "membership")


def _accessible_unit_ids(user, association_id=None):
    """Unit IDs available through staff assignments, unit appointments or global management."""
    from apps.organizations.models import OrganizationalUnit
    from apps.organizations.permissions import managed_association_ids

    unit_ids = set(_active_assignments(user).values_list("unit_id", flat=True))
    unit_ids.update(active_unit_appointment_ids(user, association=association_id))
    managed_ids = managed_association_ids(user)
    if association_id is not None:
        managed_ids &= {getattr(association_id, "pk", association_id)}
    if managed_ids:
        unit_ids.update(
            OrganizationalUnit.objects.filter(
                association_id__in=managed_ids,
                association__is_active=True,
                is_active=True,
            ).values_list("pk", flat=True)
        )
    return unit_ids


def _has_secretariat_access(user, association_id):
    if _active_assignments(user).filter(
        membership__association_id=association_id,
        unit__code__iexact="secretariat",
    ).exists():
        return True
    from apps.organizations.permissions import has_association_wide_management_access
    return has_association_wide_management_access(user, association_id)


def _require_active_staff(user) :
    if not getattr(user, "is_active", False) :
        raise PermissionDenied("حساب کاربری فعال نیست.")
    if MemberProfile.objects.filter(user_id = user.pk).exists() :
        raise PermissionDenied("حساب وکیل یا کارآموز به کارتابل کارکنان دسترسی ندارد.")
    if not user.groups.filter(name__in = (EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME)).exists() :
        raise PermissionDenied("حساب شما در گروه کارکنان یا مدیران قرار ندارد.")
    if not _active_memberships(user).exists() :
        raise PermissionDenied("حساب شما همکاری فعال با کانون ندارد.")


def _require_delivery_access(user):
    """Allow staff and explicitly appointed professionals into their own unit inboxes."""
    if not getattr(user, "is_active", False):
        raise PermissionDenied("حساب کاربری فعال نیست.")
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        if not active_unit_appointment_ids(user):
            raise PermissionDenied("برای مشاهده کارتابل واحد، انتساب سازمانی فعال لازم است.")
        return
    _require_active_staff(user)


def _delivery_queryset_for_user(user) :
    """Build the actor-scoped inbox queryset before confidentiality filtering."""
    unit_ids = _accessible_unit_ids(user)
    return Delivery.objects.filter(
        Q(recipient_unit_id__in=unit_ids)
        | Q(
            recipient_user_id=user.pk,
            parent_delivery__recipient_unit_id__in=unit_ids,
        )
    ).select_related(
        "letter",
        "letter__association",
        "letter__origin_unit",
        "recipient_unit",
        "recipient_user",
        "assigned_by",
        "parent_delivery",
    ).distinct()


def _delivery_querysets_for_user(user) :
    """Return mutually exclusive unit and personal Delivery inbox branches.

    Delivery.sec_delivery_one_rcpt enforces that a row has exactly one of
    recipient_unit or recipient_user. The two branches therefore cannot
    overlap and can safely be combined with UNION ALL.
    """
    unit_ids = _accessible_unit_ids(user)
    base = Delivery.objects.select_related(
        "letter",
        "letter__association",
        "letter__origin_unit",
        "recipient_unit",
        "recipient_user",
        "assigned_by",
        "parent_delivery",
    ).order_by()

    unit_deliveries = base.filter(recipient_unit_id__in=unit_ids)
    personal_deliveries = base.filter(
        recipient_user_id=user.pk,
        parent_delivery__recipient_unit_id__in=unit_ids,
    )
    return unit_deliveries, personal_deliveries


def _visible_deliveries(user) :
    return filter_visible_content_deliveries(
        user,
        _delivery_queryset_for_user(user),
    )



def _visible_delivery_details(user) :
    """Deliveries the user may inspect, including records they issued.

    Issued records are restricted to associations in which the user still
    has an active staff membership. This does not add those records to inbox.
    """
    association_ids = _active_memberships(user).values_list(
        "association_id",
        flat = True,
    )

    visible_deliveries = _delivery_queryset_for_user(user).distinct()

    issued_deliveries = Delivery.objects.filter(
        assigned_by_id = user.pk,
        letter__association_id__in = association_ids,
    ).select_related(
        "letter",
        "letter__association",
        "letter__origin_unit",
        "recipient_unit",
        "recipient_user",
        "assigned_by",
        "parent_delivery",
    ).distinct()

    return (visible_deliveries | issued_deliveries).distinct()



def _delivery_context_unit(delivery) :
    current = delivery
    visited = set()
    while current is not None :
        if current.pk in visited :
            return None
        visited.add(current.pk)
        if current.recipient_unit_id :
            return current.recipient_unit
        current = current.parent_delivery
    return None


def _is_tracking_only_delivery(user, delivery) :
    return (
            delivery.parent_delivery_id is not None
            and delivery.assigned_by_id == user.pk
    )


def _can_act_on_delivery(user, delivery) :
    if _is_tracking_only_delivery(user, delivery) :
        return False

    unit = _delivery_context_unit(delivery)
    if unit is None :
        return False
    if delivery.recipient_user_id and delivery.recipient_user_id != user.pk :
        return False
    if _active_assignments(user).filter(unit_id = unit.pk).exists() :
        return True
    if has_active_unit_appointment(user, unit):
        return True
    from apps.organizations.permissions import has_association_wide_management_access
    return has_association_wide_management_access(user, unit.association_id)


def _can_manage_delivery(user, delivery) :
    if _is_tracking_only_delivery(user, delivery) :
        return False
    if not delivery.recipient_unit_id :
        return False
    return has_active_unit_role(
        user,
        delivery.recipient_unit,
        UnitAssignment.Role.UNIT_MANAGER,
    )


def _can_route_delivery(user, delivery):
    """Managers may route normally; Secretariat staff may route first intake only."""
    from .workflow_services import is_workflow_controlled_delivery

    if _is_tracking_only_delivery(user, delivery):
        return False
    if is_workflow_controlled_delivery(delivery):
        return False
    if not delivery.recipient_unit_id:
        return False
    if not can_view_confidential_delivery_content(actor=user, delivery=delivery):
        return False
    if _can_manage_delivery(user, delivery):
        return True

    # Separation of duties: a regular Secretariat employee may forward a
    # root incoming item only when another authorized employee registered it.
    # Ordinary staff in other units, child deliveries, and self-registered
    # intake items remain non-routable.
    return (
        delivery.parent_delivery_id is None
        and delivery.letter.direction == Letter.Direction.INCOMING
        and (delivery.recipient_unit.code or "").casefold() == "secretariat"
        and delivery.status in {
            Delivery.Status.PENDING,
            Delivery.Status.RECEIVED,
            Delivery.Status.READ,
            Delivery.Status.IN_PROGRESS,
        }
        and delivery.assigned_by_id != user.pk
        and _active_assignments(user).filter(
            unit_id=delivery.recipient_unit_id,
            role=UnitAssignment.Role.STAFF,
        ).exists()
    )
def _can_handle_workflow_delivery(user, delivery) :
    """Allow inspection only when this user owns the delivery's current workflow stage.

    The workflow service checks the active run, exact current delivery, current
    stage assignment, association membership, and any delegated assignment.
    Stale/parent deliveries and users who merely know the URL remain denied.
    """
    from .workflow_services import can_user_act_on_workflow_delivery

    return can_user_act_on_workflow_delivery(
        delivery = delivery,
        actor = user,
    ) is True


def _get_visible_delivery(user, delivery_id) :
    # Workflow authorization is an independent, narrowly scoped path. A
    # member-President (or an explicitly delegated employee) may open only
    # the exact current workflow delivery, without becoming a staff account.
    workflow_delivery = (
        Delivery.objects.select_related(
            "letter",
            "letter__association",
            "letter__origin_unit",
            "recipient_unit",
            "recipient_user",
            "assigned_by",
            "parent_delivery",
            "parent_delivery__recipient_unit",
            "parent_delivery__parent_delivery",
        )
        .filter(pk=delivery_id)
        .first()
    )
    if (
        workflow_delivery is not None
        and _can_handle_workflow_delivery(user, workflow_delivery)
        and can_view_confidential_delivery_content(actor=user, delivery=workflow_delivery)
    ):
        return workflow_delivery

    _require_delivery_access(user)
    visible_details = _visible_delivery_details(user)

    # First: normal content access through the centralized policy.
    delivery = (
        filter_visible_content_deliveries(
            user,
            visible_details.filter(pk = delivery_id),
        ).first()
    )
    if delivery is not None :
        return delivery

    # Load the exact delivery for narrowly scoped manager/workflow checks.
    delivery = workflow_delivery

    if delivery is not None :
        # A responsible manager must not be reduced to tracking-only
        # merely because they also created the personal referral.
        if (
                delivery.letter.confidentiality
                == Letter.Confidentiality.CONFIDENTIAL
                and is_delivery_unit_manager(user, delivery)
        ) :
            return delivery

        # Workflow access is permitted only when the content policy also
        # authorizes this actor.
        if (
                _can_handle_workflow_delivery(user, delivery)
                and can_view_confidential_delivery_content(
            actor = user,
            delivery = delivery,
        )
        ) :
            return delivery

    # Tracking-only access is deliberately checked last.
    tracking_delivery = visible_details.filter(pk = delivery_id).first()
    if (
            tracking_delivery is not None
            and _is_tracking_only_delivery(user, tracking_delivery)
    ) :
        return tracking_delivery

    raise Http404



def _request_metadata(request) :
    return {
        "ip_address" : request.META.get("REMOTE_ADDR") or None,
        "user_agent" : request.META.get("HTTP_USER_AGENT", "")[:500],
    }


def _show_validation_error(request, error) :
    messages.error(request, " ".join(error.messages))


def _secretariat_unit_for_user(user, association_id) :
    unit_ids = _active_assignments(user).filter(
        membership__association_id = association_id,
        unit__code__iexact = "secretariat",
    ).values_list("unit_id", flat = True)
    from apps.organizations.models import OrganizationalUnit

    unit = OrganizationalUnit.objects.filter(pk__in = unit_ids).first()
    if unit is None :
        from apps.organizations.permissions import has_association_wide_management_access
        if has_association_wide_management_access(user, association_id):
            unit = OrganizationalUnit.objects.filter(
                association_id=association_id,
                association__is_active=True,
                code__iexact="secretariat",
                is_active=True,
            ).first()
    if unit is None :
        raise PermissionDenied("برای ثبت دبیرخانه، انتساب فعال به واحد دبیرخانه یا سمت مدیر داخلی کانون لازم است.")
    return unit


@login_required
def dashboard(request) :
    if (
        MemberProfile.objects.filter(user_id=request.user.pk).exists()
        and active_unit_appointment_ids(request.user)
    ):
        return redirect("secretariat:inbox")
    _require_active_staff(request.user)
    deliveries = _visible_deliveries(request.user)
    drafts = Letter.objects.filter(
        created_by = request.user,
        status = Letter.Status.DRAFT,
    ).select_related("association")[:8]

    context = {
        "pending_count" : deliveries.filter(status = Delivery.Status.PENDING).count(),
        "in_progress_count" : deliveries.filter(status = Delivery.Status.IN_PROGRESS).count(),
        "completed_count" : deliveries.filter(status = Delivery.Status.COMPLETED).count(),
        "recent_deliveries" : deliveries.order_by("-sent_at", "-pk")[:8],
        "drafts" : drafts,
        "active_units" : _active_assignments(request.user),
    }
    return render(request, "secretariat/dashboard.html", context)


@dataclass(frozen=True)
class _UnifiedInboxEntry:
    """One row in the mixed correspondence inbox without merging DB models."""

    kind: str
    pk: int
    sort_at: object
    delivery: object = None
    online_request: object = None
    can_process: bool = False

    @property
    def recipient_user_id(self):
        """Preserve the legacy delivery-row attribute on unified inbox entries."""
        if self.delivery is None:
            return None
        return self.delivery.recipient_user_id


def _build_unified_inbox_page(*, deliveries, online_requests, user, page_number, page_size=25):
    """Merge two already-authorized querysets and paginate without loading all rows."""
    total_count = deliveries.count() + online_requests.count()
    paginator = Paginator(range(total_count), page_size)
    page_obj = paginator.get_page(page_number)

    offset = (page_obj.number - 1) * page_size
    fetch_limit = offset + page_size

    entries = [
        _UnifiedInboxEntry(
            kind="delivery",
            pk=item.pk,
            sort_at=item.sent_at,
            delivery=item,
        )
        for item in deliveries.order_by("-sent_at", "-pk")[:fetch_limit]
    ]

    # The request list is already scoped by _visible_requests. Operational
    # processing is narrower still: only the assigned, active receptionist.
    processable_association_ids = set()
    if online_requests.exists():
        from .access import active_online_request_reception_assignments

        processable_association_ids = set(
            active_online_request_reception_assignments(user).values_list(
                "unit__association_id", flat=True
            )
        )

    entries.extend(
        _UnifiedInboxEntry(
            kind="online_request",
            pk=item.pk,
            sort_at=item.updated_at,
            online_request=item,
            can_process=(
                item.assigned_to_id == user.pk
                and item.association_id in processable_association_ids
            ),
        )
        for item in online_requests.order_by("-updated_at", "-pk")[:fetch_limit]
    )

    entries.sort(
        key=lambda item: (item.sort_at, item.kind, item.pk),
        reverse=True,
    )
    page_obj.object_list = entries[offset:offset + page_size]
    return page_obj


@login_required
def delivery_list(request) :
    """Unified inbox for visible letter deliveries and online requests."""
    # Keep the existing staff check as the only gateway to letter deliveries.
    # Leadership and the global superuser may enter this page through their
    # existing read-only online-request scope, without receiving letter access.
    has_staff_access = False
    try:
        _require_active_staff(request.user)
        has_staff_access = True
    except PermissionDenied:
        pass

    from .online_request_views import _visible_requests

    has_request_access = False
    try:
        visible_requests = _visible_requests(request.user).prefetch_related(None)
        has_request_access = True
    except PermissionDenied:
        visible_requests = OnlineRequest.objects.none()

    has_unit_appointment_access = bool(active_unit_appointment_ids(request.user))
    has_delivery_access = has_staff_access or has_unit_appointment_access

    if not has_delivery_access and not has_request_access:
        raise PermissionDenied("برای مشاهده کارتابل مکاتبات مجوز لازم را ندارید.")

    from .delivery_filtering import filter_delivery_sent_date_range
    from .online_request_filtering import filter_submission_date_range

    box_choices = (
        ("action", "نیازمند اقدام"),
        ("forwarded", "ارجاع‌های من"),
        ("history", "همه سوابق"),
    )
    selected_box = (request.GET.get("box") or "action").strip()
    valid_boxes = {value for value, _label in box_choices}
    if selected_box not in valid_boxes:
        selected_box = "action"

    # Only the actionable delivery inbox uses UNION ALL. Other boxes retain
    # their existing visibility and issued-record semantics.
    delivery_query_branches = None
    if has_delivery_access:
        if selected_box == "action":
            delivery_query_branches = list(
                _delivery_querysets_for_user(request.user)
            )
            delivery_query_branches = [
                branch.filter(status__in=(
                    Delivery.Status.PENDING,
                    Delivery.Status.RECEIVED,
                    Delivery.Status.READ,
                    Delivery.Status.IN_PROGRESS,
                )).exclude(
                    Q(parent_delivery__isnull=False, assigned_by_id=request.user.pk)
                )
                for branch in delivery_query_branches
            ]
            deliveries = Delivery.objects.none()
        elif selected_box == "forwarded":
            deliveries = _visible_delivery_details(request.user).filter(
                assigned_by_id=request.user.pk,
                parent_delivery__isnull=False,
            )
        else:
            deliveries = _visible_delivery_details(request.user)
    else:
        deliveries = Delivery.objects.none()

    if has_request_access and selected_box in ("action", "history"):
        if selected_box == "action":
            # RETURNED means the lawyer owes the next response, not Secretariat.
            online_requests = visible_requests.filter(
                status__in=(
                    OnlineRequest.Status.SUBMITTED,
                    OnlineRequest.Status.IN_REVIEW,
                )
            )
        else:
            online_requests = visible_requests
    else:
        online_requests = OnlineRequest.objects.none()

    # Prefix mixed status choices to avoid collisions such as the two distinct
    # meanings of "returned". Bare legacy values continue to mean Delivery status.
    raw_status = (request.GET.get("status") or "").strip()
    delivery_statuses = {value for value, _label in Delivery.Status.choices}
    request_statuses = {value for value, _label in OnlineRequest.Status.choices}
    if raw_status.startswith("delivery:") and raw_status.split(":", 1)[1] in delivery_statuses:
        selected_status = raw_status
    elif raw_status.startswith("request:") and raw_status.split(":", 1)[1] in request_statuses:
        selected_status = raw_status
    elif raw_status in delivery_statuses:
        selected_status = f"delivery:{raw_status}"
    elif raw_status in request_statuses:
        selected_status = f"request:{raw_status}"
    else:
        selected_status = ""

    if selected_status.startswith("delivery:"):
        selected_delivery_status = selected_status.split(":", 1)[1]
        if delivery_query_branches is not None:
            delivery_query_branches = [
                branch.filter(status=selected_delivery_status)
                for branch in delivery_query_branches
            ]
        else:
            deliveries = deliveries.filter(status=selected_delivery_status)
        online_requests = OnlineRequest.objects.none()
    elif selected_status.startswith("request:"):
        online_requests = online_requests.filter(
            status=selected_status.split(":", 1)[1]
        )
        delivery_query_branches = None
        deliveries = Delivery.objects.none()

    query = (request.GET.get("q") or "").strip()
    if query:
        delivery_search = (
            Q(letter__subject__icontains=query)
            | Q(letter__registration_number__icontains=query)
            | Q(letter__sender_reference_number__icontains=query)
            | Q(letter__sender_name__icontains=query)
            | member_profile_search_q(
                query,
                prefix="child_deliveries__recipient_user__member_profile__",
            )
        )
        if delivery_query_branches is not None:
            # The reverse child-delivery search is multi-valued; de-duplicate
            # within each recipient branch before UNION ALL.
            delivery_query_branches = [
                branch.filter(delivery_search).distinct()
                for branch in delivery_query_branches
            ]
        elif has_delivery_access:
            deliveries = deliveries.filter(delivery_search).distinct()
        else:
            deliveries = Delivery.objects.none()

        online_requests = online_requests.filter(
            Q(reference_code__icontains=query)
            | Q(subject__icontains=query)
            | Q(member_profile__first_name__icontains=query)
            | Q(member_profile__last_name__icontains=query)
            | Q(member_profile__user__mobile__icontains=query)
            | Q(member_profile__license_number__icontains=query)
        )

    date_from_value = (request.GET.get("date_from") or "").strip()
    date_to_value = (request.GET.get("date_to") or "").strip()
    date_filter_errors = []
    if has_delivery_access:
        if delivery_query_branches is not None:
            filtered_branches = []
            for branch in delivery_query_branches:
                filtered_branch, branch_errors = filter_delivery_sent_date_range(
                    branch,
                    date_from_value,
                    date_to_value,
                )
                filtered_branches.append(filtered_branch)
                date_filter_errors.extend(branch_errors)
            delivery_query_branches = filtered_branches
        else:
            deliveries, delivery_date_errors = filter_delivery_sent_date_range(
                deliveries,
                date_from_value,
                date_to_value,
            )
            date_filter_errors.extend(delivery_date_errors)

    online_requests, request_date_errors = filter_submission_date_range(
        online_requests,
        date_from_value,
        date_to_value,
    )
    date_filter_errors.extend(request_date_errors)
    for error in dict.fromkeys(date_filter_errors):
        messages.error(request, error)

    if has_delivery_access:
        # Preserve the centralized confidentiality policy. Apply it separately
        # to each branch after user filters, then combine only authorized rows.
        if delivery_query_branches is not None:
            visible_branches = [
                filter_visible_content_deliveries(request.user, branch)
                for branch in delivery_query_branches
            ]
            deliveries = visible_branches[0].union(
                visible_branches[1],
                all=True,
            )
        else:
            deliveries = filter_visible_content_deliveries(
                request.user,
                deliveries,
            )

    if selected_box == "history" and online_requests.exists():
        # If the formal letter is already present in the filtered, visible
        # delivery list, it represents the converted request and prevents a
        # duplicate row. Otherwise retain the leadership/reception history row.
        visible_letter_ids = deliveries.order_by().values_list("letter_id", flat=True)
        online_requests = online_requests.exclude(
            status=OnlineRequest.Status.REGISTERED,
            registered_letter_id__in=visible_letter_ids,
        )

    page_obj = _build_unified_inbox_page(
        deliveries=deliveries,
        online_requests=online_requests,
        user=request.user,
        page_number=request.GET.get("page"),
    )

    status_choices = tuple(
        (f"delivery:{value}", f"نامه · {label}")
        for value, label in Delivery.Status.choices
    ) + tuple(
        (f"request:{value}", f"درخواست برخط · {label}")
        for value, label in OnlineRequest.Status.choices
    )

    return render(
        request,
        "secretariat/inbox.html",
        {
            "page_obj": page_obj,
            "status_choices": status_choices,
            "selected_status": selected_status,
            "query": query,
            "selected_box": selected_box,
            "box_choices": box_choices,
            "date_from": date_from_value,
            "date_to": date_to_value,
            "can_create_letters" : has_staff_access and _active_assignments(request.user).exists(),
        },
    )




@login_required
def letter_create(request) :
    """One-screen letter intake, with a legacy-compatible draft option."""
    _require_active_staff(request.user)
    if request.method == "POST" :
        form = LetterIntakeForm(request.POST, request.FILES, user = request.user)
        action = (request.POST.get("workflow_action") or "draft").strip()
        if form.is_valid() :
            data = form.cleaned_data
            if action == "draft" :
                try :
                    letter = create_draft_letter(
                        association_id = form.association.pk,
                        actor = request.user,
                        subject = data["subject"],
                        direction = data["direction"],
                        priority = data["priority"],
                        body = data["body"],
                        confidentiality = data["confidentiality"],
                        sender_name = data["sender_name"],
                        sender_reference_number = data["sender_reference_number"],
                        sender_date = data["sender_date"],
                        origin_unit_id = data["origin_unit"].pk if data["origin_unit"] else None,
                        recipient_name = data["recipient_name"],
                        recipient_organization = data["recipient_organization"],
                        recipient_department = data["recipient_department"],
                        recipient_address = data["recipient_address"],
                        previous_letter_direction = data["previous_letter_direction"] if data[
                            "has_previous_correspondence"] else None,
                        previous_letter_id = data["previous_letter_id"] if data[
                            "has_previous_correspondence"] else None,
                    )
                    if data["attachments"] :
                        upload_letter_attachments(
                            letter_id = letter.pk,
                            actor = request.user,
                            files = data["attachments"],
                        )
                    messages.success(request, "پیش‌نویس نامه و پیوست‌های آن ذخیره شد.")
                    return redirect("secretariat:letter_detail", pk = letter.pk)
                except ValidationError as exc :
                    _show_validation_error(request, exc)
            elif action == "register" :
                can_register_for_association = _has_secretariat_access(
                    request.user,
                    form.association.pk,
                )
                if not can_register_for_association :
                    form.add_error(
                        None,
                        "برای ثبت نهایی باید به واحد دبیرخانه سازمان محل انتساب خود دسترسی فعال داشته باشید.",
                    )
                elif False :
                    form.add_error("registration_number", "برای ثبت نهایی، شماره ثبت دبیرخانه الزامی است.")
                else :
                    try :
                        intake_unit = _secretariat_unit_for_user(
                            request.user,
                            form.association.pk,
                        )
                        letter, intake_delivery, final_delivery = create_register_and_route_letter(
                            association_id = form.association.pk,
                            actor = request.user,
                            subject = data["subject"],
                            direction = data["direction"],
                            priority = data["priority"],
                            body = data["body"],
                            confidentiality = data["confidentiality"],
                            sender_name = data["sender_name"],
                            sender_reference_number = data["sender_reference_number"],
                            sender_date = data["sender_date"],
                            origin_unit_id = data["origin_unit"].pk if data["origin_unit"] else None,
                            recipient_name = data["recipient_name"],
                            recipient_organization = data["recipient_organization"],
                            recipient_department = data["recipient_department"],
                            recipient_address = data["recipient_address"],
                            previous_letter_direction = data["previous_letter_direction"] if data[
                                "has_previous_correspondence"] else None,
                            previous_letter_id = data["previous_letter_id"] if data[
                                "has_previous_correspondence"] else None,
                            registration_number = "",
                            intake_unit_id = intake_unit.pk,
                            recipient_unit_id = data["recipient_unit"].pk if data["recipient_unit"] else None,
                            internal_note = data["internal_note"],
                            files = data["attachments"],
                            **_request_metadata(request),
                        )
                        if final_delivery.pk != intake_delivery.pk :
                            messages.success(
                                request,
                                f"نامه با شماره ثبت {letter.registration_number} ثبت و به واحد «{final_delivery.recipient_unit.name}» ارجاع شد.",
                            )
                        else :
                            messages.success(
                                request,
                                f"نامه با شماره ثبت {letter.registration_number} ثبت و وارد کارتابل دبیرخانه شد.",
                            )
                        return redirect("secretariat:delivery_detail", pk = intake_delivery.pk)
                    except ValidationError as exc :
                        _show_validation_error(request, exc)
                    except IntegrityError :
                        form.add_error(
                            "registration_number",
                            "این شماره ثبت قبلاً برای نامه دیگری در دبیرخانه استفاده شده است.",
                        )
            else :
                form.add_error(None, "عملیات درخواستی معتبر نیست. صفحه را تازه‌سازی و دوباره تلاش کنید.")
    else :
        form = LetterIntakeForm(user = request.user)

    association = form.association
    if association is not None :
        latest_statuses = (Letter.Status.REGISTERED, Letter.Status.ARCHIVED, Letter.Status.CANCELED)
        latest_incoming_number = (
                Letter.objects.filter(
                    association_id = association.pk,
                    direction = Letter.Direction.INCOMING,
                    status__in = latest_statuses,
                    registered_at__isnull = False,
                    registration_number__gt = "",
                ).order_by("-registered_at", "-pk").values_list("registration_number", flat = True).first()
                or "هنوز نامه‌ای ثبت نشده"
        )
        latest_outgoing_number = (
                Letter.objects.filter(
                    association_id = association.pk,
                    direction = Letter.Direction.OUTGOING,
                    status__in = latest_statuses,
                    registered_at__isnull = False,
                    registration_number__gt = "",
                ).order_by("-registered_at", "-pk").values_list("registration_number", flat = True).first()
                or "هنوز نامه‌ای ثبت نشده"
        )
        letter_association_id = association.pk
    else :
        latest_incoming_number = "کانون فعالی برای حساب شما پیدا نشد"
        latest_outgoing_number = "کانون فعالی برای حساب شما پیدا نشد"
        letter_association_id = ""

    return render(
        request,
        "secretariat/letter_form.html",
        {
            "form" : form,
            "title" : "ثبت و ارجاع نامه",
            "can_initial_route" : form.has_initial_route_access,
            "can_register_letter" : bool(
                association is not None
                and _has_secretariat_access(request.user, association.pk)
            ),
            "latest_incoming_number" : latest_incoming_number,
            "latest_outgoing_number" : latest_outgoing_number,
            "letter_association_id" : letter_association_id,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def outgoing_letter_create(request):
    """Create an outgoing draft or register and issue it in one operation."""
    _require_active_staff(request.user)
    if request.method == "POST":
        form = OutgoingLetterIntakeForm(request.POST, request.FILES, user=request.user)
        action = (request.POST.get("workflow_action") or "register").strip()
        if form.is_valid():
            data = form.cleaned_data
            # Defensive compatibility: some deployed form variants may omit the
            # signatory fields from cleaned_data even though the fields are bound.
            # Re-run the declared field validators before using their POST values.
            for field_name in ("signatory_name", "signatory_title"):
                if field_name not in data:
                    raw_value = request.POST.get(field_name, "")
                    field = form.fields.get(field_name)
                    if field is not None:
                        try:
                            data[field_name] = field.clean(raw_value)
                        except ValidationError as exc:
                            form.add_error(field_name, exc)
                            data[field_name] = ""
                    else:
                        # Keep deployments with a partially declared form safe as
                        # well: accept only short text, then enforce non-empty below.
                        value = str(raw_value or "").strip()
                        if len(value) > 250:
                            form.add_error(None, "طول اطلاعات امضاکننده نباید بیش از ۲۵۰ نویسه باشد.")
                            value = ""
                        data[field_name] = value

            data.setdefault("signatory_name", "")
            data.setdefault("signatory_title", "")
            metadata = {
                "recipient_name": data.get("recipient_name", ""),
                "recipient_organization": data.get("recipient_organization", ""),
                "recipient_department": data.get("recipient_department", ""),
                "recipient_address": data.get("recipient_address", ""),
                "recipient_title": data.get("recipient_title", ""),
                "issue_date": data.get("issue_date"),
                "beneficiary_name": data.get("beneficiary_name", ""),
                "beneficiary_license_number": data.get("beneficiary_license_number", ""),
                "signatory_name": data.get("signatory_name", ""),
                "signatory_title": data.get("signatory_title", ""),
                "registry_note": data.get("registry_note", ""),
            }
            # HMB_OUTGOING_LETTER_CREATE_FIX_V2
            if action == "draft":
                try:
                    letter = create_draft_letter(
                        association_id=form.association.pk,
                        actor=request.user,
                        subject=data["subject"],
                        direction=Letter.Direction.OUTGOING,
                        priority=data["priority"],
                        body=data["body"],
                        confidentiality=data["confidentiality"],
                        origin_unit_id=data["origin_unit"].pk if data["origin_unit"] else None,
                        **metadata,
                    )
                    if data["attachments"]:
                        upload_letter_attachments(
                            letter_id=letter.pk,
                            actor=request.user,
                            files=data["attachments"],
                        )
                    messages.success(request, "پیش‌نویس نامه صادره ذخیره شد.")
                    return redirect("secretariat:letter_detail", pk=letter.pk)
                except ValidationError as exc:
                    _show_validation_error(request, exc)
            elif action == "register":
                if not data["issue_date"]:
                    form.add_error("issue_date", "برای ثبت نهایی، تاریخ صدور الزامی است.")
                if not (data.get("signatory_name") or "").strip():
                    form.add_error("signatory_name", "برای ثبت نهایی، نام امضاکننده الزامی است.")
                if not (data.get("signatory_title") or "").strip():
                    form.add_error("signatory_title", "برای ثبت نهایی، سمت امضاکننده الزامی است.")
                if form.errors:
                    pass
                elif not _has_secretariat_access(request.user, form.association.pk):
                    form.add_error(None, "برای ثبت نهایی نامه صادره، دسترسی فعال دبیرخانه لازم است.")
                else:
                    try:
                        intake_unit = _secretariat_unit_for_user(
                            request.user, form.association.pk
                        )
                        letter, intake_delivery, final_delivery = create_register_and_route_letter(
                            association_id=form.association.pk,
                            actor=request.user,
                            subject=data["subject"],
                            registration_number="",
                            intake_unit_id=intake_unit.pk,
                            direction=Letter.Direction.OUTGOING,
                            priority=data["priority"],
                            body=data["body"],
                            confidentiality=data["confidentiality"],
                            origin_unit_id=data["origin_unit"].pk if data["origin_unit"] else None,
                            files=data["attachments"],
                            **metadata,
                            **_request_metadata(request),
                        )
                        messages.success(
                            request,
                            f"نامه صادره با شماره {letter.registration_number} ثبت نهایی شد.",
                        )
                        return redirect("secretariat:letter_detail", pk=letter.pk)
                    except ValidationError as exc:
                        _show_validation_error(request, exc)
                    except IntegrityError:
                        form.add_error(None, "ثبت نامه به دلیل تعارض هم‌زمان انجام نشد؛ دوباره تلاش کنید.")
            else:
                form.add_error(None, "عملیات درخواستی معتبر نیست.")
    else:
        form = OutgoingLetterIntakeForm(user=request.user)

    association = form.association
    can_register = bool(
        association is not None
        and _has_secretariat_access(request.user, association.pk)
    )
    return render(
        request,
        "secretariat/outgoing_letter_form.html",
        {
            "form": form,
            "can_register_letter": can_register,
            "latest_outgoing_number": (
                Letter.objects.filter(
                    association_id=association.pk,
                    direction=Letter.Direction.OUTGOING,
                    status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED, Letter.Status.CANCELED),
                    registered_at__isnull=False,
                    registration_number__gt="",
                ).order_by("-registered_at", "-pk")
                .values_list("registration_number", flat=True).first()
                if association else None
            ),
        },
    )


@login_required
def letter_draft_list(request) :
    """List only the current employee's own unregistered letter drafts."""
    _require_active_staff(request.user)
    drafts = (
        Letter.objects.filter(
            created_by = request.user,
            status = Letter.Status.DRAFT,
        )
        .select_related("association")
        .order_by("-created_at", "-pk")
    )
    page_obj = Paginator(drafts, 25).get_page(request.GET.get("page"))
    return render(request, "secretariat/draft_list.html", {"page_obj" : page_obj})


@login_required
def letter_detail(request, pk):
    _require_active_staff(request.user)
    letter = get_object_or_404(
        Letter.objects.select_related("association", "created_by", "origin_unit"),
        pk=pk,
    )

    if letter.status == Letter.Status.DRAFT:
        can_register = _has_secretariat_access(request.user, letter.association_id)
        if letter.created_by_id != request.user.pk:
            raise PermissionDenied("فقط ایجادکننده پیش‌نویس مجاز به مشاهده آن است.")
        return render(
            request,
            "secretariat/letter_detail.html",
            {
                "letter": letter,
                "is_draft": True,
                "can_register": can_register,
                "attachments": letter.attachments.all(),
            },
        )

    delivery_candidates = _visible_delivery_details(request.user).filter(letter=letter)
    visible_deliveries = filter_visible_content_deliveries(
        request.user, delivery_candidates
    ).select_related(
        "recipient_unit", "recipient_user", "assigned_by", "parent_delivery"
    ).order_by("sent_at", "pk")
    if not visible_deliveries.exists():
        raise Http404

    from apps.members.online_request_forms import SIGNATURE_ATTACHMENT_NAME

    attachments = (
        letter.attachments
        .exclude(original_name=SIGNATURE_ATTACHMENT_NAME)
        .exclude(original_name__startswith="__lawyer_signature__")
    )
    registry_url_name = (
        "secretariat:outgoing_letters"
        if letter.direction == Letter.Direction.OUTGOING
        else "secretariat:incoming_letters"
    )
    return render(
        request,
        "secretariat/letter_detail.html",
        {
            "letter": letter,
            "is_draft": False,
            "delivery_records": visible_deliveries,
            "attachments": attachments,
            "registry_url_name": registry_url_name,
        },
    )


@login_required
@require_POST
def letter_upload_attachments(request, pk) :
    _require_active_staff(request.user)
    letter = get_object_or_404(Letter, pk = pk, created_by = request.user, status = Letter.Status.DRAFT)
    files = request.FILES.getlist("files")
    if not files :
        messages.error(request, "حداقل یک فایل برای بارگذاری انتخاب کنید.")
        return redirect("secretariat:letter_detail", pk = letter.pk)
    try :
        attachments = upload_letter_attachments(
            letter_id = letter.pk,
            actor = request.user,
            files = files,
        )
        messages.success(request, f"{len(attachments)} پیوست با موفقیت بارگذاری شد.")
    except ValidationError as exc :
        _show_validation_error(request, exc)
    return redirect("secretariat:letter_detail", pk = letter.pk)


@login_required
def letter_register(request, pk) :
    _require_active_staff(request.user)
    letter = get_object_or_404(Letter, pk = pk)
    if letter.status != Letter.Status.DRAFT :
        messages.info(request, "این نامه قبلاً از وضعیت پیش‌نویس خارج شده است.")
        return redirect("secretariat:letter_detail", pk = letter.pk)

    if letter.created_by_id != request.user.pk :
        raise PermissionDenied("فقط ایجادکننده پیش‌نویس مجاز به ثبت آن است.")

    intake_unit = _secretariat_unit_for_user(request.user, letter.association_id)
    if request.method == "POST" :
        form = RegistrationForm(
            request.POST,
            association_id = letter.association_id,
            letter_id = letter.pk,
        )
        if form.is_valid() :
            try :
                letter, delivery = register_letter(
                    letter_id = letter.pk,
                    actor = request.user,
                    registration_number = "",
                    previous_letter_direction = form.cleaned_data["previous_letter_direction"],
                    previous_letter_id = form.cleaned_data["previous_letter_id"] if form.cleaned_data[
                        "has_previous_correspondence"] else None,
                    intake_unit_id = intake_unit.pk,
                    **_request_metadata(request),
                )
                messages.success(request, "نامه در دبیرخانه ثبت شد.")
                return redirect("secretariat:delivery_detail", pk = delivery.pk)
            except ValidationError as exc :
                _show_validation_error(request, exc)
            except IntegrityError :
                messages.error(
                    request,
                    "این شماره ثبت قبلاً استفاده شده یا هم‌زمان توسط کارمند دیگری ثبت شده است. "
                    "لطفاً شماره دیگری وارد کنید.",
                )
    else :
        form = RegistrationForm(
            association_id = letter.association_id,
            letter_id = letter.pk,
        )

    last_registered_number = ""
    if letter.direction in (Letter.Direction.INCOMING, Letter.Direction.OUTGOING) :
        last_registered_number = (
                Letter.objects.filter(
                    association_id = letter.association_id,
                    direction = letter.direction,
                    status__in = (Letter.Status.REGISTERED, Letter.Status.ARCHIVED, Letter.Status.CANCELED),
                    registered_at__isnull = False,
                    registration_number__gt = "",
                )
                .order_by("-registered_at", "-pk")
                .values_list("registration_number", flat = True)
                .first()
                or ""
        )

    return render(
        request,
        "secretariat/action_form.html",
        {
            "form" : form,
            "title" : "ثبت نامه در دبیرخانه",
            "cancel_url" : reverse("secretariat:letter_detail", args = (letter.pk,)),
            "show_last_registered_number" : letter.direction in (Letter.Direction.INCOMING, Letter.Direction.OUTGOING),
            "last_registered_number" : last_registered_number,
            "letter_direction_label" : letter.get_direction_display(),
            "show_letter_history_fields" : True,
            "letter_association_id" : letter.association_id,
        },
    )


@login_required
def delivery_detail(request, pk) :
    from apps.members.online_request_forms import SIGNATURE_ATTACHMENT_NAME
    delivery = _get_visible_delivery(request.user, pk)

    is_tracking_only = _is_tracking_only_delivery(
        request.user,
        delivery,
    )

    can_act = (
            _can_act_on_delivery(request.user, delivery)
            and not is_tracking_only
    )

    can_manage = (
            _can_manage_delivery(request.user, delivery)
            and not is_tracking_only
    )

    # A current workflow assignee may read the letter and its attachments,
    # but does not inherit unit-management actions or internal unit history.
    can_view_workflow_content = _can_handle_workflow_delivery(
        request.user,
        delivery,
    )

    can_view_as_unit_manager = (
            delivery.letter.confidentiality == Letter.Confidentiality.CONFIDENTIAL
            and is_delivery_unit_manager(request.user, delivery)
    )

    can_view_content = (
            (can_act or can_view_workflow_content or can_view_as_unit_manager)
            and can_view_confidential_delivery_content(
        actor = request.user,
        delivery = delivery,
    )
    )

    can_perform_delivery_actions = can_act and can_view_content
    can_view_internal_history = can_view_content and (
        can_perform_delivery_actions or can_view_workflow_content
    )
    # Cancellation authority belongs to the responsible unit manager.
    if delivery.letter.direction == Letter.Direction.INCOMING :
        cancellation_unit = OrganizationalUnit.objects.filter(
            association_id = delivery.letter.association_id,
            code__iexact = "secretariat",
        ).first()
    else :
        cancellation_unit = delivery.letter.origin_unit

    can_cancel_letter = (
            can_view_content
            and not is_tracking_only
            and delivery.letter.status in (
                Letter.Status.REGISTERED,
                Letter.Status.ARCHIVED,
            )
            and cancellation_unit is not None
            and cancellation_unit.is_active
            and cancellation_unit.association.is_active
            and has_active_unit_role(
        request.user,
        cancellation_unit,
        UnitAssignment.Role.UNIT_MANAGER,
    )
    )
    if can_view_internal_history :
        if can_view_workflow_content:
            # Exact current workflow assignees may inspect this letter's audit
            # trail and direct child referrals, but gain no unit-management
            # permission and no access to unrelated deliveries.
            child_queryset = Delivery.objects.filter(parent_delivery=delivery)
        else:
            child_queryset = _visible_delivery_details(request.user).filter(parent_delivery=delivery)
        child_deliveries = (
            filter_visible_content_deliveries(
                request.user,
                child_queryset.select_related("letter", "recipient_unit", "recipient_user"),
            )
            .order_by("sent_at")
        )
        events = delivery.events.select_related("actor").all()
    else :
        child_deliveries = Delivery.objects.none()
        events = delivery.events.none()

    from apps.secretariat.models import OnlineRequest
    from apps.secretariat.access import can_view_online_request

    linked_request = OnlineRequest.objects.filter(
        registered_letter_id = delivery.letter_id,
    ).first()

    can_view_linked_request_attachments = (
            linked_request is not None
            and can_view_online_request(request.user, linked_request)
    )


    can_list_attachments = (
            can_view_content or can_view_linked_request_attachments
    )

    attachments = (
        delivery.letter.attachments
        .exclude(original_name = SIGNATURE_ATTACHMENT_NAME)
        .exclude(original_name__startswith = "__lawyer_signature__")
        if can_list_attachments
        else delivery.letter.attachments.none()
    )
    cancellation_record = None

    if (
            can_view_content
            and delivery.letter.status == Letter.Status.CANCELED
    ) :
        cancellation_record = (
            LetterCancellation.objects
            .filter(letter_id = delivery.letter_id)
            .select_related("canceled_by")
            .first()
        )

    is_open = delivery.status not in {
        Delivery.Status.COMPLETED,
        Delivery.Status.RETURNED,
        Delivery.Status.CANCELED,
    }
    from .online_request_models import OnlineRequest

    is_online_request_letter = OnlineRequest.objects.filter(
        registered_letter_id = delivery.letter_id
    ).exists()

    can_edit_letter = (
            can_view_content
            and delivery.parent_delivery_id is None
            and delivery.recipient_unit_id is not None
            and delivery.recipient_unit.code.casefold() == "secretariat"
            and delivery.letter.status == Letter.Status.REGISTERED
            and not is_online_request_letter
            and delivery.status in (
                Delivery.Status.PENDING,
                Delivery.Status.RECEIVED,
                Delivery.Status.READ,
                Delivery.Status.IN_PROGRESS,
            )
            and not delivery.child_deliveries.exists()
    )
    letter_edit_form = LetterContentUpdateForm(initial = {
        "subject" : delivery.letter.subject,
        "body" : sanitize_rich_html(delivery.letter.body),
    })

    can_send_to_member = (
                                 delivery.recipient_unit_id is not None
                                 and _active_assignments(request.user)
                                 .filter(unit_id = delivery.recipient_unit_id)
                                 .exists()
                                 and delivery.recipient_unit.code.casefold() == "secretariat"
                                 and delivery.letter.status == Letter.Status.REGISTERED
                                 and delivery.status not in {
                                     Delivery.Status.COMPLETED,
                                     Delivery.Status.RETURNED,
                                     Delivery.Status.CANCELED,
                                 }
                                 and not is_tracking_only
                         ) and (
                                 delivery.letter.confidentiality != Letter.Confidentiality.CONFIDENTIAL
                                 or _can_manage_delivery(request.user, delivery)
                         )

    # HMB_SECRETARIAT_PRESIDENT_SELECTIVE_REVIEW_V1
    from .workflow_services import can_start_secretariat_president_review
    president_workflow_start_url = (
        reverse("secretariat:workflow_send_to_president", args=(delivery.pk,))
        if can_start_secretariat_president_review(delivery=delivery, actor=request.user)
        else None
    )

    context = {
        "can_send_to_member" : can_send_to_member,
        "can_edit_letter" : can_edit_letter,
        "letter_edit_form" : letter_edit_form,
        "delivery" : delivery,
        "letter" : delivery.letter,
        "is_tracking_only" : is_tracking_only,
        "is_tracking_only_view" : is_tracking_only and not can_view_content,
        "child_deliveries" : child_deliveries,
        "events" : events,
        "attachments" : attachments,
        "can_list_attachments" : can_list_attachments,
        "can_view_content" : can_view_content,
        "can_view_internal_history" : can_view_internal_history,
        "workflow_action_url" : (
            reverse("secretariat:workflow_delivery_action", args=(delivery.pk,))
            if can_view_workflow_content else None
        ),
        "president_workflow_start_url" : president_workflow_start_url,
        "can_download_attachments" : can_view_content,
        "can_receive" : (
                can_perform_delivery_actions
                and delivery.status == Delivery.Status.PENDING
        ),
        "can_view" : (
                can_perform_delivery_actions
                and delivery.status in (
                    Delivery.Status.PENDING,
                    Delivery.Status.RECEIVED,
                    Delivery.Status.READ,
                    Delivery.Status.IN_PROGRESS,
                )
        ),
        "can_start" : (
                can_perform_delivery_actions
                and delivery.status in (
                    Delivery.Status.RECEIVED,
                    Delivery.Status.READ,
                )
        ),
        "can_complete" : (
                can_perform_delivery_actions
                and delivery.status in (
                    Delivery.Status.RECEIVED,
                    Delivery.Status.READ,
                    Delivery.Status.IN_PROGRESS,
                )
        ),
        "can_return" : (
                can_perform_delivery_actions
                and delivery.status in (
                    Delivery.Status.PENDING,
                    Delivery.Status.RECEIVED,
                    Delivery.Status.READ,
                    Delivery.Status.IN_PROGRESS,
                )
        ),
        "can_route" : _can_route_delivery(request.user, delivery) and is_open,
        "can_assign" : can_manage and is_open,
        "can_cancel_letter" : can_cancel_letter,
        "cancellation_record" : cancellation_record,
    }

    # این return باید در سطح اصلی تابع باشد؛
    # نباید داخل هیچ شرط if یا else قرار بگیرد.
    return render(
        request,
        "secretariat/delivery_detail.html",
        context,
    )

@login_required
@require_POST
def delivery_cancel_letter(request, pk):
    _require_active_staff(request.user)

    delivery = _get_visible_delivery(request.user, pk)
    if request.POST.get("confirm_cancellation") != "1" :
        messages.error(
            request,
            "برای ابطال نامه، تأیید نهایی الزامی است.",
        )
        return redirect(
            "secretariat:delivery_detail",
            pk = delivery.pk,
        )

    try:
        cancel_registered_letter(
            letter_id=delivery.letter_id,
            actor=request.user,
            reason=request.POST.get("reason", ""),
            **_request_metadata(request),
        )

        messages.success(
            request,
            "نامه با موفقیت باطل شد و سابقه ابطال آن ثبت گردید.",
        )

    except ValidationError as exc:
        _show_validation_error(request, exc)

    return redirect(
        "secretariat:delivery_detail",
        pk = delivery.pk,
    )

@login_required
@require_POST
def edit_delivery_letter(request, pk) :
    delivery = _get_visible_delivery(request.user, pk)
    form = LetterContentUpdateForm(request.POST)
    if not form.is_valid() :
        for errors in form.errors.values() :
            for error in errors :
                messages.error(request, error)
        return redirect("secretariat:delivery_detail", pk = delivery.pk)

    try :
        update_letter_content(
            delivery_id = delivery.pk,
            actor = request.user,
            subject = form.cleaned_data["subject"],
            body = form.cleaned_data["body"],
            **_request_metadata(request),
        )
        messages.success(request, "متن نامه با موفقیت ذخیره شد و در تاریخچه ثبت گردید.")
    except ValidationError as exc :
        _show_validation_error(request, exc)
    return redirect("secretariat:delivery_detail", pk = delivery.pk)


@login_required
def route_delivery(request, pk) :
    delivery = _get_visible_delivery(request.user, pk)
    if not delivery.recipient_unit_id :
        raise PermissionDenied("ارجاع به واحد فقط از کارتابل واحد امکان‌پذیر است.")
    if not _can_route_delivery(request.user, delivery) :
        raise PermissionDenied("برای ارجاع این نامه مجوز لازم را ندارید.")

    if request.method == "POST" :
        form = RouteDeliveryForm(request.POST, delivery = delivery)
        if form.is_valid() :
            try :
                child = route_delivery_to_unit(
                    delivery_id = delivery.pk,
                    recipient_unit_id = form.cleaned_data["recipient_unit"].pk,
                    actor = request.user,
                    internal_note = form.cleaned_data["internal_note"],
                    allow_initial_secretariat_staff=not _can_manage_delivery(request.user, delivery),
                    **_request_metadata(request),
                )
                messages.success(request, "نامه به واحد مقصد ارجاع شد.")
                return redirect("secretariat:delivery_detail", pk = child.pk)
            except ValidationError as exc :
                _show_validation_error(request, exc)
            except IntegrityError :
                messages.error(request, "ارجاع تکراری است یا اطلاعات مقصد هم‌زمان تغییر کرده است.")
    else :
        form = RouteDeliveryForm(delivery = delivery)

    return render(
        request,
        "secretariat/action_form.html",
        {"form" : form, "title" : "ارجاع به واحد سازمانی",
         "cancel_url" : reverse("secretariat:delivery_detail", args = (delivery.pk,))},
    )


@login_required
def assign_delivery(request, pk) :
    delivery = _get_visible_delivery(request.user, pk)
    if not delivery.recipient_unit_id :
        raise PermissionDenied("تخصیص به کارمند فقط از کارتابل واحد امکان‌پذیر است.")
    if not _can_manage_delivery(request.user, delivery) :
        raise PermissionDenied("فقط مسئول همین واحد مجاز به تخصیص نامه است.")

    if request.method == "POST" :
        form = AssignDeliveryForm(request.POST, delivery = delivery)
        if form.is_valid() :
            try :
                child = assign_delivery_to_employee(
                    delivery_id = delivery.pk,
                    recipient_user_id = form.cleaned_data["recipient_user"].pk,
                    actor = request.user,
                    internal_note = form.cleaned_data["internal_note"],
                    **_request_metadata(request),
                )
                messages.success(request, "نامه به کارمند انتخاب‌شده تخصیص یافت.")
                return redirect("secretariat:delivery_detail", pk = child.pk)
            except ValidationError as exc :
                _show_validation_error(request, exc)
            except IntegrityError :
                messages.error(request, "تخصیص تکراری است یا اطلاعات کارمند هم‌زمان تغییر کرده است.")
    else :
        form = AssignDeliveryForm(delivery = delivery)

    return render(
        request,
        "secretariat/action_form.html",
        {"form" : form, "title" : "تخصیص به کارمند",
         "cancel_url" : reverse("secretariat:delivery_detail", args = (delivery.pk,))},
    )


@login_required
@require_POST
def delivery_action(request, pk, action) :
    delivery = _get_visible_delivery(request.user, pk)
    handlers = {
        "received" : mark_delivery_received,
        "viewed" : mark_delivery_viewed,
        "start" : start_delivery_work,
        "complete" : complete_delivery,
    }
    handler = handlers.get(action)
    if handler is None :
        raise Http404

    try :
        if not _can_act_on_delivery(request.user, delivery):
            raise ValidationError("مجوز اقدام روی این ارجاع را ندارید.")
        kwargs = {
            "delivery_id" : delivery.pk,
            "actor" : request.user,
            **_request_metadata(request),
        }
        if action in {"start", "complete"} :
            kwargs["description"] = request.POST.get("description", "").strip()
        handler(**kwargs)
        messages.success(request, "وضعیت ارجاع به‌روزرسانی شد.")
    except ValidationError as exc :
        _show_validation_error(request, exc)
    return redirect("secretariat:delivery_detail", pk = delivery.pk)


@login_required
def delivery_return(request, pk) :
    delivery = _get_visible_delivery(request.user, pk)
    if not _can_act_on_delivery(request.user, delivery) :
        raise PermissionDenied("شما مجاز به عودت این ارجاع نیستید.")
    if request.method == "POST" :
        form = ReturnDeliveryForm(request.POST)
        if form.is_valid() :
            try :
                return_delivery(
                    delivery_id = delivery.pk,
                    actor = request.user,
                    reason = form.cleaned_data["reason"],
                    **_request_metadata(request),
                )
                messages.success(request, "ارجاع با ذکر علت عودت داده شد.")
                return redirect("secretariat:delivery_detail", pk = delivery.pk)
            except ValidationError as exc :
                _show_validation_error(request, exc)
    else :
        form = ReturnDeliveryForm()

    return render(
        request,
        "secretariat/action_form.html",
        {"form" : form, "title" : "عودت ارجاع",
         "cancel_url" : reverse("secretariat:delivery_detail", args = (delivery.pk,))},
    )


@login_required
@require_POST
def attachment_download(request, delivery_id, attachment_id) :
    # PRIVATE_ATTACHMENT_DOWNLOAD_HARDENING_V1
    delivery = _get_visible_delivery(request.user, delivery_id)
    file_handle = None
    try :
        attachment = get_attachment_download_target(
            delivery_id = delivery.pk,
            attachment_id = attachment_id,
            actor = request.user,
        )
        # Open the stored object first. An audit event is written only after
        # storage confirms that the actual file can be opened.
        file_handle = attachment.file.open("rb")
        record_attachment_download(
            delivery_id = delivery.pk,
            attachment_id = attachment.pk,
            actor = request.user,
            **_request_metadata(request),
        )
    except ValidationError as exc :
        if file_handle is not None :
            file_handle.close()
        _show_validation_error(request, exc)
        return redirect("secretariat:delivery_detail", pk = delivery.pk)
    except (OSError, ValueError, SuspiciousFileOperation) :
        if file_handle is not None :
            file_handle.close()
        raise Http404("فایل پیوست در مخزن فایل پیدا نشد.")
    except Exception :
        if file_handle is not None :
            file_handle.close()
        raise

    filename = attachment.original_name.replace("\\", "/").rsplit("/", 1)[-1] or f"attachment-{attachment.pk}"
    response = FileResponse(
        file_handle,
        as_attachment = True,
        filename = filename,
        content_type = attachment.content_type or "application/octet-stream",
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
