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
from django.views.decorators.http import require_POST

from .models import OnlineRequest, OnlineRequestAttachment
from .online_request_forms import OnlineRequestRegistrationForm, OnlineRequestRejectionForm
from .online_request_services import (
    record_online_request_attachment_download,
    register_online_request,
    reject_online_request,
    start_online_request_review,
)
from .views import _active_assignments, _require_active_staff
from .online_request_filtering import filter_submission_date_range
from .rich_text import sanitize_rich_html

SIGNATURE_ATTACHMENT_NAME = "امضای وکیل.png"


def _visible_requests(user) :
    _require_active_staff(user)
    assignments = _active_assignments(user).filter(unit__code__iexact = "secretariat")
    if not assignments.exists() :
        raise PermissionDenied("برای مشاهده درخواست‌ها باید به واحد دبیرخانه منتسب باشید.")
    association_ids = assignments.values_list("unit__association_id", flat = True)
    return OnlineRequest.objects.filter(association_id__in = association_ids).select_related(
        "association", "member_profile__user", "reviewed_by", "registered_letter"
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
def request_detail(request, pk) :
    online_request = get_object_or_404(_visible_requests(request.user), pk = pk)
    can_review = online_request.status in (OnlineRequest.Status.SUBMITTED, OnlineRequest.Status.IN_REVIEW)
    return render(request, "secretariat/online_request_detail.html", {
        "online_request" : online_request,
        "events" : online_request.events.select_related("actor").all(),
        "register_form" : OnlineRequestRegistrationForm(),
        "reject_form" : OnlineRequestRejectionForm(),
        "can_review" : can_review,
    })


@login_required
def request_print(request, pk) :
    """Print view for authorized Secretariat staff; signature remains private."""
    online_request = get_object_or_404(_visible_requests(request.user), pk = pk)
    signature = online_request.attachments.filter(original_name = SIGNATURE_ATTACHMENT_NAME).first()
    signature_data_uri = ""
    if signature :
        try :
            with signature.file.open("rb") as source :
                encoded = base64.b64encode(source.read()).decode("ascii")
            signature_data_uri = f"data:image/png;base64,{encoded}"
        except (OSError, ValueError) :
            raise Http404("فایل امضای این درخواست پیدا نشد.")
    response = render(request, "secretariat/online_request_print.html", {
        "online_request" : online_request,
        "signature_data_uri" : signature_data_uri,
        "clean_body" : sanitize_rich_html(online_request.body_html),
    })
    response["Cache-Control"] = "private, no-store"
    return response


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
def register_request(request, pk) :
    online_request = get_object_or_404(_visible_requests(request.user), pk = pk)
    form = OnlineRequestRegistrationForm(request.POST)
    if not form.is_valid() :
        for errors in form.errors.values() :
            for error in errors :
                messages.error(request, error)
        return redirect("secretariat:online_request_detail", pk = pk)
    try :
        register_online_request(
            request_id = online_request.pk,
            actor = request.user,
            registration_number = form.cleaned_data["registration_number"],
            request = request,
        )
        messages.success(request, "درخواست تأیید و به نامه وارده دبیرخانه تبدیل شد.")
    except (ValidationError, PermissionDenied) as exc :
        _show_errors(request, exc)
    except IntegrityError :
        messages.error(request, "شماره ثبت تکراری است یا درخواست هم‌زمان توسط کاربر دیگری ثبت شده است.")
    return redirect("secretariat:online_request_detail", pk = pk)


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
