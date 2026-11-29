from __future__ import annotations

import base64
from datetime import datetime, time, timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from apps.members.models import MemberProfile
from apps.secretariat.models import OnlineRequest, OnlineRequestAttachment, OnlineRequestEvent
from apps.secretariat.online_request_services import (
    record_online_request_attachment_download,
    submit_online_request,
)
from apps.secretariat.rich_text import sanitize_rich_html

from apps.members.membership_policy import ensure_active_membership_for_submission

from .online_request_forms import OnlineRequestSubmissionForm, SIGNATURE_ATTACHMENT_NAME
from .online_request_assistant import build_template_payload, build_member_template_context


def _member_profile(user):
    if not user.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")
    profile = MemberProfile.objects.select_related("user").filter(user_id=user.pk).first()
    if profile is None or not user.groups.filter(name="Members").exists():
        raise PermissionDenied("این بخش فقط برای حساب‌های فعال گروه اعضای کانون دارای پرونده عضویت است.")
    return profile


def _visible_attachments(online_request):
    return online_request.attachments.exclude(original_name=SIGNATURE_ATTACHMENT_NAME)


@login_required(login_url="accounts:lawyer_login")
def my_requests(request):
    profile = _member_profile(request.user)
    queryset = OnlineRequest.objects.filter(member_profile=profile).prefetch_related("attachments")
    status = (request.GET.get("status") or "").strip()
    valid_statuses = {value for value, _label in OnlineRequest.Status.choices}
    if status in valid_statuses:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(Q(reference_code__icontains=query) | Q(subject__icontains=query))

    date_from_raw = (request.GET.get("date_from") or "").strip()
    date_to_raw = (request.GET.get("date_to") or "").strip()
    date_from = parse_date(date_from_raw) if date_from_raw else None
    date_to = parse_date(date_to_raw) if date_to_raw else None
    date_filter_valid = True

    if date_from_raw and date_from is None:
        messages.warning(request, "تاریخ شروع معتبر نیست؛ قالب تاریخ باید سال-ماه-روز باشد.")
        date_filter_valid = False
    if date_to_raw and date_to is None:
        messages.warning(request, "تاریخ پایان معتبر نیست؛ قالب تاریخ باید سال-ماه-روز باشد.")
        date_filter_valid = False
    if date_from and date_to and date_from > date_to:
        messages.warning(request, "تاریخ شروع نمی‌تواند بعد از تاریخ پایان باشد.")
        date_filter_valid = False

    if date_filter_valid and (date_from or date_to):
        current_tz = timezone.get_current_timezone()

        def local_midnight(day):
            value = datetime.combine(day, time.min)
            if settings.USE_TZ:
                return timezone.make_aware(value, current_tz)
            return value

        if date_from:
            queryset = queryset.filter(submitted_at__gte=local_midnight(date_from))
        if date_to:
            # Exclusive upper bound includes every time on the selected end day.
            queryset = queryset.filter(submitted_at__lt=local_midnight(date_to + timedelta(days=1)))

    page_obj = Paginator(queryset.order_by("-submitted_at", "-pk"), 25).get_page(request.GET.get("page"))
    return render(request, "members/online_request_list.html", {
        "profile": profile,
        "page_obj": page_obj,
        "selected_status": status,
        "status_choices": OnlineRequest.Status.choices,
        "query": query,
        "date_from": date_from_raw,
        "date_to": date_to_raw,
        "total_count": OnlineRequest.objects.filter(member_profile=profile).count(),
    })


@login_required(login_url="accounts:lawyer_login")
@transaction.atomic
def new_request(request):
    profile = _member_profile(request.user)
    # ACTIVE_MEMBERSHIP_SUBMISSION_POLICY_V1
    try:
        ensure_active_membership_for_submission(profile)
    except PermissionDenied:
        messages.warning(request, "به دلیل غیرفعال یا تعلیق بودن وضعیت عضویت، ثبت درخواست جدید امکان‌پذیر نیست. سوابق قبلی همچنان در دسترس شماست.")
        return redirect("accounts:lawyer_online_requests")

    if request.method == "POST":
        form = OnlineRequestSubmissionForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                signature_file = SimpleUploadedFile(
                    name=SIGNATURE_ATTACHMENT_NAME,
                    content=form.cleaned_data["signature_data"],
                    content_type="image/png",
                )
                files = list(form.cleaned_data["attachments"]) + [signature_file]
                online_request = submit_online_request(
                    member_profile=profile,
                    actor=request.user,
                    subject=form.cleaned_data["subject"],
                    request_type=form.cleaned_data["request_type"],
                    body_html=form.cleaned_data["body_html"],
                    files=files,
                    request=request,
                )

                if form.cleaned_data.get("request_template") is not None:
                    online_request.template_version = form.cleaned_data["template_version"]
                    online_request.form_data = form.cleaned_data["template_snapshot"]
                    online_request.save(update_fields=("template_version", "form_data", "updated_at"))
                messages.success(request, "درخواست امضاشده شما با موفقیت ارسال شد.")
                return redirect("accounts:lawyer_online_request_detail", pk=online_request.pk)
            except (ValidationError, PermissionDenied) as exc:
                if isinstance(exc, ValidationError):
                    for message in exc.messages:
                        messages.error(request, message)
                else:
                    raise
    else:
        form = OnlineRequestSubmissionForm()
    return render(request, "members/online_request_form.html", {"form": form, "profile": profile, "request_templates": build_template_payload(form.templates.values()), "member_template_context": build_member_template_context(profile)})


@login_required(login_url="accounts:lawyer_login")
def request_detail(request, pk):
    profile = _member_profile(request.user)
    online_request = get_object_or_404(
        OnlineRequest.objects.filter(member_profile=profile)
        .select_related("association", "registered_letter")
        .prefetch_related(
            "attachments",
            Prefetch(
                "events",
                queryset=OnlineRequestEvent.objects.exclude(
                    event_type=OnlineRequestEvent.Type.ATTACHMENT_DOWNLOADED
                ).order_by("occurred_at", "pk"),
            ),
        ),
        pk=pk,
    )
    events = online_request.events.all()
    return render(request, "members/online_request_detail.html", {
        "profile": profile,
        "online_request": online_request,
        "attachments": _visible_attachments(online_request),
        "events": events,
    })


@login_required(login_url="accounts:lawyer_login")
def request_print(request, pk):
    profile = _member_profile(request.user)
    online_request = get_object_or_404(
        OnlineRequest.objects.select_related("association", "member_profile__user")
        .filter(member_profile=profile),
        pk=pk,
    )
    signature = online_request.attachments.filter(original_name=SIGNATURE_ATTACHMENT_NAME).first()
    signature_data_uri = ""
    if signature:
        try:
            with signature.file.open("rb") as source:
                encoded = base64.b64encode(source.read()).decode("ascii")
            signature_data_uri = f"data:image/png;base64,{encoded}"
        except (OSError, ValueError):
            raise Http404("فایل امضای این درخواست پیدا نشد.")
    response = render(request, "members/online_request_print.html", {
        "profile": profile,
        "online_request": online_request,
        "signature_data_uri": signature_data_uri,
        "clean_body": sanitize_rich_html(online_request.body_html),
    })
    response["Cache-Control"] = "private, no-store"
    return response


@login_required(login_url="accounts:lawyer_login")
@require_POST
def download_attachment(request, pk, attachment_id):
    profile = _member_profile(request.user)
    online_request = get_object_or_404(OnlineRequest, pk=pk, member_profile=profile)
    attachment = get_object_or_404(
        OnlineRequestAttachment,
        pk=attachment_id,
        online_request=online_request,
    )
    record_online_request_attachment_download(
        online_request=online_request,
        attachment=attachment,
        actor=request.user,
        request=request,
    )
    try:
        attachment.file.open("rb")
    except (OSError, ValueError):
        raise Http404("فایل پیوست پیدا نشد.")
    response = FileResponse(
        attachment.file,
        as_attachment=True,
        filename=attachment.original_name,
        content_type="application/octet-stream",
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
