import re
from datetime import datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.jalali_datetime_utils import jalali_to_gregorian
from apps.members.models import MemberProfile
from apps.accounts.managers import MEMBERS_GROUP_NAME
from apps.members.utils import member_profile_search_q
from apps.secretariat.member_delivery_services import (
    get_member_attachment_download_target,
    mark_member_delivery_viewed,
    record_member_attachment_download,
)
from apps.secretariat.models import Delivery, Letter


def _require_member(request):
    user = request.user
    if not user.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")
    profile = (
        MemberProfile.objects.select_related("user")
        .filter(user_id=user.pk)
        .first()
    )
    if profile is None or not user.groups.filter(name=MEMBERS_GROUP_NAME).exists():
        raise PermissionDenied("این بخش فقط برای حساب فعال گروه اعضای کانون دارای پرونده عضویت است.")
    return profile


def _member_deliveries(user):
    """Return only registered direct notices addressed to this member."""
    return (
        Delivery.objects.filter(
            recipient_user_id=user.pk,
            recipient_unit__isnull=True,
            parent_delivery__recipient_unit__code__iexact="secretariat",
            letter__status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED),
        )
        .select_related(
            "letter",
            "letter__association",
            "assigned_by",
            "parent_delivery",
            "parent_delivery__recipient_unit",
        )
        .prefetch_related("letter__attachments")
        .distinct()
    )


# JALALI_MEMBER_INBOX_FILTER_V2
_MEMBER_INBOX_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)


def _parse_jalali_inbox_date(value):
    """Parse a user-entered Jalali date (Persian, Arabic, or Latin digits)."""
    raw = str(value or "").strip().translate(_MEMBER_INBOX_DIGITS)
    raw = raw.replace("\u200e", "").replace("\u200f", "")
    match = re.fullmatch(r"(\d{4})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{1,2})", raw)
    if not match:
        return None
    try:
        return jalali_to_gregorian(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def _member_inbox_local_day_start(day):
    """Return the start of a calendar day in the project's active timezone."""
    return timezone.make_aware(
        datetime.combine(day, time.min),
        timezone.get_current_timezone(),
    )


@login_required(login_url="accounts:lawyer_login")
def lawyer_inbox(request):
    """Lawyer inbox; never exposes internal delivery events or routing history."""
    profile = _require_member(request)
    base_queryset = _member_deliveries(request.user)
    deliveries = base_queryset

    selected_status = (request.GET.get("status") or "").strip()
    valid_statuses = {value for value, _label in Delivery.Status.choices}
    if selected_status in valid_statuses:
        deliveries = deliveries.filter(status=selected_status)
    else:
        selected_status = ""

    query = (request.GET.get("q") or "").strip()
    if query:
        deliveries = deliveries.filter(
            Q(letter__subject__icontains=query)
            | Q(letter__registration_number__icontains=query)
            | Q(letter__sender_name__icontains=query)
            | member_profile_search_q(
                query,
                prefix="recipient_user__member_profile__",
            )
        ).distinct()

    # JALALI_MEMBER_INBOX_FILTER_V2: inclusive Jalali date range on sent_at.
    date_from_raw = (request.GET.get("date_from") or "").strip()[:20]
    date_to_raw = (request.GET.get("date_to") or "").strip()[:20]
    date_from = _parse_jalali_inbox_date(date_from_raw)
    date_to = _parse_jalali_inbox_date(date_to_raw)
    date_from_invalid = bool(date_from_raw and date_from is None)
    date_to_invalid = bool(date_to_raw and date_to is None)

    if date_from:
        deliveries = deliveries.filter(
            sent_at__gte=_member_inbox_local_day_start(date_from)
        )
    if date_to:
        deliveries = deliveries.filter(
            sent_at__lt=_member_inbox_local_day_start(date_to + timedelta(days=1))
        )

    paginator = Paginator(deliveries.order_by("-sent_at", "-pk"), 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "profile": profile,
        "page_obj": page_obj,
        "query": query,
        "selected_status": selected_status,
        "date_from": date_from_raw,
        "date_to": date_to_raw,
        "date_from_invalid": date_from_invalid,
        "date_to_invalid": date_to_invalid,
        "status_choices": Delivery.Status.choices,
        "total_count": base_queryset.count(),
        "unread_count": base_queryset.filter(read_at__isnull=True).count(),
        "read_count": base_queryset.filter(read_at__isnull=False).count(),
    }
    return render(request, "members/lawyer_inbox.html", context)


@login_required(login_url="accounts:lawyer_login")
def lawyer_delivery_detail(request, pk):
    _require_member(request)
    delivery = get_object_or_404(_member_deliveries(request.user), pk=pk)

    if delivery.status in (
        Delivery.Status.PENDING,
        Delivery.Status.RECEIVED,
        Delivery.Status.READ,
    ) and delivery.read_at is None:
        try:
            delivery = mark_member_delivery_viewed(
                delivery_id=delivery.pk,
                actor=request.user,
                ip_address=request.META.get("REMOTE_ADDR") or None,
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:500],
            )
        except ValidationError as exc:
            messages.error(request, "ثبت مشاهده ابلاغ انجام نشد: " + " ".join(exc.messages))
            return redirect("accounts:lawyer_dashboard")

    # Deliberately do not query DeliveryEvent here. Event history is internal
    # to the Bar Association staff and remains available in the staff portal.
    attachments = delivery.letter.attachments.all().order_by("uploaded_at", "pk")

    return render(
        request,
        "members/lawyer_delivery_detail.html",
        {
            "delivery": delivery,
            "letter": delivery.letter,
            "attachments": attachments,
        },
    )


@login_required(login_url="accounts:lawyer_login")
@require_POST
def lawyer_attachment_download(request, delivery_id, attachment_id):
    # PRIVATE_ATTACHMENT_DOWNLOAD_HARDENING_V1
    _require_member(request)
    delivery = get_object_or_404(_member_deliveries(request.user), pk=delivery_id)
    file_handle = None
    try:
        attachment = get_member_attachment_download_target(
            delivery_id=delivery.pk,
            attachment_id=attachment_id,
            actor=request.user,
        )
        file_handle = attachment.file.open("rb")
        record_member_attachment_download(
            delivery_id=delivery.pk,
            attachment_id=attachment.pk,
            actor=request.user,
            ip_address=request.META.get("REMOTE_ADDR") or None,
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:500],
        )
    except ValidationError as exc:
        if file_handle is not None:
            file_handle.close()
        messages.error(request, "دانلود پیوست انجام نشد: " + " ".join(exc.messages))
        return redirect("accounts:lawyer_delivery_detail", pk=delivery.pk)
    except (OSError, ValueError, SuspiciousFileOperation):
        if file_handle is not None:
            file_handle.close()
        raise Http404("فایل پیوست در مخزن فایل پیدا نشد.")
    except Exception:
        if file_handle is not None:
            file_handle.close()
        raise

    filename = attachment.original_name.replace("\\", "/").rsplit("/", 1)[-1]
    filename = filename or f"attachment-{attachment.pk}"
    response = FileResponse(
        file_handle,
        as_attachment=True,
        filename=filename,
        content_type=attachment.content_type or "application/octet-stream",
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
