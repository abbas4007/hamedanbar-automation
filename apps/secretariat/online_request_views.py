from __future__ import annotations

import base64

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError, SuspiciousFileOperation
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import OnlineRequest, OnlineRequestAttachment
from .online_request_forms import OnlineRequestRejectionForm, OnlineRequestRouteForm
from .online_request_routing_services import route_online_request_to_unit
from .online_request_services import (
    record_online_request_attachment_download,
    register_online_request,
    reject_online_request,
    start_online_request_review,
)
from .views import _require_active_staff
from .online_request_filtering import filter_submission_date_range
from .rich_text import sanitize_rich_html
from .online_request_printing import (
    get_online_request_signature_data_uri,
    render_online_request_pdf,
)

SIGNATURE_ATTACHMENT_NAME = "امضای وکیل.png"


def _visible_requests(user) :
    """Return only requests visible to this user's online-request role."""
    from django.db.models import Q

    from apps.members.models import MemberProfile
    from .access import (
        active_online_request_reception_assignments,
        active_staff_assignments,
    )
    from .workflow_services import workflow_leadership_association_ids

    if (
            not getattr(user, "is_authenticated", False)
            or not getattr(user, "is_active", False)
    ) :
        raise PermissionDenied("حساب کاربری فعال نیست.")

    queryset = OnlineRequest.objects.all()

    # Global superuser: read access across all associations.
    if getattr(user, "is_superuser", False) :
        return queryset.select_related(
            "association",
            "member_profile__user",
            "reviewed_by",
            "registered_letter",
            "assigned_to",
            "current_unit",
        ).prefetch_related("attachments")

    # A member account remains a member, but a separately appointed President
    # may monitor requests of the appointed association as a read-only leader.
    leadership_association_ids = workflow_leadership_association_ids(user)
    if MemberProfile.objects.filter(user_id=user.pk).exists() and not leadership_association_ids:
        raise PermissionDenied("حساب وکیل یا کارآموز به این بخش دسترسی ندارد.")

    receptionist_assignments = active_online_request_reception_assignments(user)
    unit_assignments = active_staff_assignments(user)

    receptionist_association_ids = receptionist_assignments.values_list(
        "unit__association_id",
        flat = True,
    )
    routed_unit_ids = unit_assignments.values_list("unit_id", flat=True)

    has_routed_work = queryset.filter(current_unit_id__in=routed_unit_ids).exists()
    if not leadership_association_ids and not receptionist_assignments.exists() and not has_routed_work:
        raise PermissionDenied("برای مشاهده درخواست‌ها مجوز لازم را ندارید.")

    return queryset.filter(
        (
            Q(association_id__in=leadership_association_ids)
            & ~Q(member_profile__user_id=user.pk)
        )
        | Q(
            assigned_to_id = user.pk,
            association_id__in = receptionist_association_ids,
            current_unit__isnull=True,
        )
        | Q(current_unit_id__in=routed_unit_ids)
    ).select_related(
        "association",
        "member_profile__user",
        "reviewed_by",
        "registered_letter",
        "assigned_to",
        "current_unit",
    ).prefetch_related("attachments")


def _show_errors(request, exc) :
    if isinstance(exc, ValidationError) :
        for message in exc.messages :
            messages.error(request, message)
    else :
        raise exc


@login_required
def request_list(request) :
    queryset = _visible_requests(request.user)
    status = request.GET.get("status", "").strip()
    valid_statuses = {value for value, _label in OnlineRequest.Status.choices}
    if status in valid_statuses :
        queryset = queryset.filter(status = status)
    request_type = (request.GET.get("request_type") or "").strip()
    valid_request_types = {value for value, _label in OnlineRequest.RequestType.choices}
    if request_type in valid_request_types :
        queryset = queryset.filter(request_type = request_type)
    query = request.GET.get("q", "").strip()
    if query :
        queryset = queryset.filter(
            Q(reference_code__icontains = query)
            | Q(subject__icontains = query)
            | Q(member_profile__first_name__icontains = query)
            | Q(member_profile__last_name__icontains = query)
            | Q(member_profile__user__mobile__icontains = query)
            | Q(member_profile__license_number__icontains = query)
        )
    date_from_value = request.GET.get("date_from", "").strip()
    date_to_value = request.GET.get("date_to", "").strip()
    queryset, date_filter_errors = filter_submission_date_range(
        queryset,
        date_from_value,
        date_to_value,
    )
    for error in date_filter_errors :
        messages.error(request, error)

    page_obj = Paginator(queryset.order_by("-submitted_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )
    return render(request, "secretariat/online_request_list.html", {
        "page_obj" : page_obj,
        "status_choices" : OnlineRequest.Status.choices,
        "request_type_choices" : OnlineRequest.RequestType.choices,
        "selected_request_type" : request_type,
        "selected_status" : status,
        "query" : query,
        "date_from" : date_from_value,
        "date_to" : date_to_value,
    })


@login_required
def request_detail(request, pk):
    # REQUEST_SCOPE_REDIRECT_V2: redirect only when the request left this user's unit scope inside their own association.
    online_request = _visible_requests(request.user).filter(pk=pk).first()
    if online_request is None:
        from django.http import Http404
        from apps.secretariat.access import active_staff_assignments
        from .workflow_services import workflow_leadership_association_ids

        target_request = (
            OnlineRequest.objects.select_related("member_profile")
            .filter(pk=pk)
            .only("association_id", "member_profile__user_id")
            .first()
        )
        if target_request is None or target_request.member_profile.user_id == request.user.pk:
            raise Http404

        leadership_association_ids = workflow_leadership_association_ids(request.user)
        has_staff_association_scope = active_staff_assignments(request.user).filter(
            membership__association_id=target_request.association_id
        ).exists()
        has_leadership_association_scope = target_request.association_id in leadership_association_ids
        if not (has_staff_association_scope or has_leadership_association_scope):
            raise Http404

        messages.info(
            request,
            "درخواست به واحد مقصد ارجاع شده یا دیگر در کارتابل جاری شما نیست.",
        )
        return redirect("secretariat:online_request_list")

    from .access import (
        can_process_online_request,
        can_process_routed_online_request,
        can_route_online_request,
    )
    from .online_request_forms import (
        OnlineRequestEmployeeReportForm,
        OnlineRequestInstructionForm,
        OnlineRequestPresidentDecisionForm,
    )

    can_review = (
        can_process_online_request(request.user, online_request)
        and online_request.status in (
            OnlineRequest.Status.SUBMITTED,
            OnlineRequest.Status.IN_REVIEW,
        )
    )
    can_process_routed = can_process_routed_online_request(request.user, online_request)
    is_assigned_president = bool(
        can_process_routed
        and online_request.routed_to_appointment_id
        and online_request.routed_to_user_id == request.user.pk
    )
    is_assigned_employee = bool(
        can_process_routed
        and online_request.current_unit_id
        and online_request.routed_to_user_id == request.user.pk
    )
    can_route = can_route_online_request(request.user, online_request)
    route_form = OnlineRequestRouteForm(
        association_id=online_request.association_id,
        current_unit_id=online_request.current_unit_id,
        submitter_user_id=online_request.member_profile.user_id,
    ) if can_route else None

    actions = online_request.actions.select_related(
        "actor", "actor_appointment__position", "actor_assignment__unit",
        "recipient_user", "recipient_appointment__position",
        "recipient_assignment__unit", "parent_action",
    ).order_by("occurred_at", "pk")

    return render(request, "secretariat/online_request_detail.html", {
        "online_request": online_request,
        "events": online_request.events.select_related("actor").all(),
        "actions": actions,
        "reject_form": OnlineRequestRejectionForm(),
        "route_form": route_form,
        "instruction_form": OnlineRequestInstructionForm() if is_assigned_president else None,
        "report_form": OnlineRequestEmployeeReportForm() if is_assigned_employee else None,
        "decision_form": OnlineRequestPresidentDecisionForm() if is_assigned_president else None,
        "can_review": can_review,
        "can_route": can_route,
        "can_issue_instruction": is_assigned_president,
        "can_submit_report": is_assigned_employee,
        "can_president_decide": is_assigned_president,
        "rejection_sms_outbox": _get_rejection_sms_outbox(online_request),
        "can_retry_rejection_sms": _can_retry_rejection_sms(request.user, online_request),
    })


@login_required
def request_print(request, pk):
    """Print view for staff authorized to see the request."""
    online_request = get_object_or_404(
        _visible_requests(request.user).prefetch_related("attachments"),
        pk=pk,
    )
    response = render(request, "online_requests/print.html", {
        "online_request": online_request,
        "back_to_secretariat": True,
        "signature_data_uri": get_online_request_signature_data_uri(online_request),
        "clean_body": sanitize_rich_html(online_request.body_html),
        "pdf_download_url": reverse("secretariat:online_request_pdf", args=[online_request.pk]),
        "pdf_mode": False,
    })
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def request_pdf(request, pk):
    """Download a signed PDF for staff authorized to see the request."""
    online_request = get_object_or_404(
        _visible_requests(request.user).prefetch_related("attachments"),
        pk=pk,
    )
    return render_online_request_pdf(request, online_request, back_to_secretariat=True)


@login_required
@require_POST
def start_review(request, pk) :
    online_request = get_object_or_404(_visible_requests(request.user), pk = pk)
    try :
        start_online_request_review(request_id = online_request.pk, actor = request.user, request = request)
        messages.success(request, "بررسی درخواست آغاز شد.")
    except (ValidationError, PermissionDenied) as exc :
        _show_errors(request, exc)
    return redirect("secretariat:online_request_detail", pk = pk)


@login_required
@require_POST
def route_request(request, pk):
    # HMB_ONLINE_REQUEST_ACTION_ROUTE_V1
    online_request = get_object_or_404(_visible_requests(request.user), pk=pk)
    from .access import can_process_routed_online_request, can_route_online_request

    if not can_route_online_request(request.user, online_request):
        raise PermissionDenied("مجوز ارجاع این درخواست را ندارید.")

    form = OnlineRequestRouteForm(
        request.POST,
        association_id=online_request.association_id,
        current_unit_id=online_request.current_unit_id,
        submitter_user_id=online_request.member_profile.user_id,
    )
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("secretariat:online_request_detail", pk=pk)

    is_assigned_president = bool(
        online_request.routed_to_appointment_id
        and online_request.routed_to_user_id == request.user.pk
        and can_process_routed_online_request(request.user, online_request)
    )
    try:
        if is_assigned_president:
            from .online_request_forms import OnlineRequestInstructionForm
            instruction_form = OnlineRequestInstructionForm(request.POST)
            if not instruction_form.is_valid():
                for errors in instruction_form.errors.values():
                    for error in errors:
                        messages.error(request, error)
                return redirect("secretariat:online_request_detail", pk=pk)
            if form.cleaned_data.get("target_kind") != "unit":
                messages.error(request, "رئیس کانون برای صدور دستور باید یک کارمند یا سمت سازمانی مقصد را انتخاب کند.")
                return redirect("secretariat:online_request_detail", pk=pk)
            from .online_request_action_services import issue_online_request_instruction
            issue_online_request_instruction(
                request_id=online_request.pk,
                recipient_assignment_id=form.cleaned_data["recipient_assignment"].pk,
                body=instruction_form.cleaned_data["body"],
                internal_note=form.cleaned_data["internal_note"],
                actor=request.user,
                request=request,
            )
            messages.success(request, "دستور رئیس ثبت و برای کارمند منتخب ارسال شد.")
        elif form.cleaned_data["target_kind"] == "president":
            from .online_request_routing_services import route_online_request_to_president
            route_online_request_to_president(
                request_id=online_request.pk,
                president_appointment_id=form.cleaned_data["recipient_appointment"].pk,
                internal_note=form.cleaned_data["internal_note"],
                actor=request.user,
                request=request,
            )
            messages.success(request, "درخواست به رئیس منصوب کانون ارجاع شد.")
        else:
            from .online_request_routing_services import route_online_request_to_unit_for_recipient
            route_online_request_to_unit_for_recipient(
                request_id=online_request.pk,
                recipient_assignment_id=form.cleaned_data["recipient_assignment"].pk,
                internal_note=form.cleaned_data["internal_note"],
                actor=request.user,
                request=request,
            )
            messages.success(request, "درخواست به کارمند انتخاب‌شده در سمت مقصد ارجاع شد.")
    except (ValidationError, PermissionDenied) as exc:
        _show_errors(request, exc)
    except IntegrityError:
        messages.error(request, "ارجاع هم‌زمان انجام نشد؛ وضعیت درخواست را دوباره بررسی کنید.")
    return redirect("secretariat:online_request_detail", pk=pk)



@login_required
@require_POST
def register_request(request, pk):
    online_request = get_object_or_404(
        _visible_requests(request.user),
        pk=pk,
    )

    try:
        register_online_request(
            request_id=online_request.pk,
            actor=request.user,
            request=request,
        )
        messages.success(
            request,
            "درخواست تأیید و با شماره ثبت خودکار به نامه وارده دبیرخانه تبدیل شد.",
        )
    except (ValidationError, PermissionDenied) as exc:
        _show_errors(request, exc)
    except IntegrityError:
        messages.error(
            request,
            "خطا در ثبت هم‌زمان درخواست؛ لطفاً وضعیت درخواست را بررسی کنید.",
        )

    return redirect("secretariat:online_request_detail", pk=pk)

@login_required
@require_POST
def reject_request(request, pk) :
    online_request = get_object_or_404(_visible_requests(request.user), pk = pk)
    form = OnlineRequestRejectionForm(request.POST)
    if not form.is_valid() :
        for errors in form.errors.values() :
            for error in errors :
                messages.error(request, error)
        return redirect("secretariat:online_request_detail", pk = pk)
    try :
        reject_online_request(
            request_id = online_request.pk,
            actor = request.user,
            reason = form.cleaned_data["reason"],
            request = request,
        )
        messages.success(request, "درخواست رد شد و نتیجه برای وکیل قابل مشاهده است.")
    except (ValidationError, PermissionDenied) as exc :
        _show_errors(request, exc)
    return redirect("secretariat:online_request_detail", pk = pk)


@login_required
@require_POST
def download_attachment(request, pk, attachment_id) :
    # PRIVATE_ATTACHMENT_DOWNLOAD_HARDENING_V1
    online_request = get_object_or_404(_visible_requests(request.user), pk = pk)
    attachment = get_object_or_404(OnlineRequestAttachment, pk = attachment_id, online_request = online_request)
    # Open the private file before writing the download audit event.
    try :
        file_handle = attachment.file.open("rb")
    except (OSError, ValueError, SuspiciousFileOperation) :
        raise Http404("Attachment not found.")

    try :
        record_online_request_attachment_download(
            online_request = online_request,
            attachment = attachment,
            actor = request.user,
            request = request,
        )
    except Exception :
        file_handle.close()
        raise

    filename = (
        SIGNATURE_ATTACHMENT_NAME if attachment.original_name == SIGNATURE_ATTACHMENT_NAME
        else attachment.original_name
    )
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1] or f"attachment-{attachment.pk}"
    response = FileResponse(
        file_handle,
        as_attachment = True,
        filename = filename,
        content_type = "application/octet-stream",
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _get_rejection_sms_outbox(online_request):
    if online_request.status != OnlineRequest.Status.REJECTED:
        return None
    from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox
    return OnlineRequestRejectionSMSOutbox.objects.filter(online_request=online_request).first()


def _can_retry_rejection_sms(user, online_request):
    if online_request.status != OnlineRequest.Status.REJECTED:
        return False
    from .access import can_process_online_request
    from .rejection_sms_outbox_models import OnlineRequestRejectionSMSOutbox
    outbox = OnlineRequestRejectionSMSOutbox.objects.filter(online_request=online_request).first()
    return bool(
        outbox
        and outbox.status == OnlineRequestRejectionSMSOutbox.Status.FAILED
        and can_process_online_request(user, online_request)
    )


@login_required
@require_POST
def retry_rejection_sms(request, pk):
    online_request = get_object_or_404(_visible_requests(request.user), pk=pk)
    from .access import can_process_online_request
    if not can_process_online_request(request.user, online_request):
        raise PermissionDenied("اجازه تلاش مجدد برای این درخواست را ندارید.")
    from .online_request_rejection_sms_services import retry_online_request_rejection_sms
    try:
        retry_online_request_rejection_sms(online_request_id=online_request.pk, actor=request.user)
    except (ValidationError, PermissionDenied) as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "درخواست تلاش مجدد برای ارسال پیامک در صف قرار گرفت.")
    return redirect("secretariat:online_request_detail", pk=pk)


# HMB_ONLINE_REQUEST_ROLE_ROUTING_V1
def _visible_requests(user):
    """Return only requests visible to this user's online-request role and exact unit assignment."""
    from django.core.exceptions import PermissionDenied
    from django.db.models import Q
    from apps.members.models import MemberProfile
    from apps.organizations.models import UnitAssignment
    from apps.organizations.appointment_permissions import active_organizational_appointments
    from .access import active_online_request_reception_assignments, active_staff_assignments
    from .workflow_services import workflow_leadership_association_ids
    from .online_request_models import OnlineRequest

    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied("حساب کاربری فعال نیست.")
    queryset = OnlineRequest.objects.all()
    if getattr(user, "is_superuser", False):
        return queryset.select_related(
            "association", "member_profile__user", "reviewed_by", "registered_letter",
            "assigned_to", "current_unit", "routed_to_user", "routed_to_appointment__position",
        ).prefetch_related("attachments")

    leadership_association_ids = workflow_leadership_association_ids(user)
    if MemberProfile.objects.filter(user_id=user.pk).exists() and not leadership_association_ids:
        raise PermissionDenied("حساب وکیل یا کارآموز به این بخش دسترسی ندارد.")

    receptionist_assignments = active_online_request_reception_assignments(user)
    unit_assignments = active_staff_assignments(user)
    receptionist_association_ids = receptionist_assignments.values_list("unit__association_id", flat=True)
    routed_unit_ids = unit_assignments.values_list("unit_id", flat=True)
    manager_unit_ids = unit_assignments.filter(role=UnitAssignment.Role.UNIT_MANAGER).values_list("unit_id", flat=True)
    president_appointment_ids = [
        appointment.pk
        for appointment in active_organizational_appointments(user, position_code="president")
    ]
    has_routed_work = queryset.filter(current_unit_id__in=routed_unit_ids).exists()
    if not leadership_association_ids and not receptionist_assignments.exists() and not has_routed_work:
        raise PermissionDenied("برای مشاهده درخواست‌ها مجوز لازم را ندارید.")

    routed_scope = Q(current_unit_id__in=routed_unit_ids) & (
        Q(routed_to_user__isnull=True)
        | Q(routed_to_user_id=user.pk)
        | Q(current_unit_id__in=manager_unit_ids)
    )
    return queryset.filter(
        (
            Q(association_id__in=leadership_association_ids)
            & ~Q(member_profile__user_id=user.pk)
        )
        | Q(
            assigned_to_id=user.pk,
            association_id__in=receptionist_association_ids,
            current_unit__isnull=True,
            routed_to_appointment__isnull=True,
        )
        | routed_scope
        | Q(routed_to_appointment_id__in=president_appointment_ids, routed_to_user_id=user.pk)
    ).select_related(
        "association", "member_profile__user", "reviewed_by", "registered_letter",
        "assigned_to", "current_unit", "routed_to_user", "routed_to_appointment__position",
    ).prefetch_related("attachments")



# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
