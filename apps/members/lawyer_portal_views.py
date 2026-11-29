from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.db.models import Count, Q
from django.utils import timezone

from apps.members.models import MemberProfile, ProfilePhotoEditWindow
from apps.secretariat.models import Delivery, Letter, OnlineRequest

from .lawyer_portal_forms import LawyerProfileForm


SIGNATURE_ATTACHMENT_NAME = "امضای وکیل.png"


def _member_profile(user):
    if not user.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")
    if not user.groups.filter(name="Members").exists():
        raise PermissionDenied("این بخش فقط برای اعضای کانون در دسترس است.")
    profile = MemberProfile.objects.select_related("user").filter(user_id=user.pk).first()
    if profile is None:
        raise PermissionDenied("پرونده عضویت برای این حساب پیدا نشد.")
    return profile


def _member_deliveries(user):
    return Delivery.objects.filter(
        recipient_user_id=user.pk,
        recipient_unit__isnull=True,
        parent_delivery__recipient_unit__code__iexact="secretariat",
        letter__status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED),
    ).select_related("letter").distinct()


def _profile_completion(profile):
    values = (
        profile.office_phone,
        profile.office_address,
        profile.postal_code,
        profile.education_level,
        profile.education_field,
        profile.university_name,
        profile.graduation_year,
        profile.practice_areas,
        bool(profile.profile_photo),
    )
    completed = sum(bool(value) for value in values)
    return round(completed * 100 / len(values))


@login_required(login_url="accounts:lawyer_login")
def dashboard(request):
    profile = _member_profile(request.user)
    request_qs = OnlineRequest.objects.filter(member_profile=profile)
    delivery_qs = _member_deliveries(request.user)
    request_counts = request_qs.aggregate(
        total=Count("pk"),
        submitted=Count("pk", filter=Q(status=OnlineRequest.Status.SUBMITTED)),
        in_review=Count("pk", filter=Q(status=OnlineRequest.Status.IN_REVIEW)),
        registered=Count("pk", filter=Q(status=OnlineRequest.Status.REGISTERED)),
        rejected=Count("pk", filter=Q(status=OnlineRequest.Status.REJECTED)),
    )
    delivery_counts = delivery_qs.aggregate(
        total=Count("pk"),
        unread=Count("pk", filter=Q(read_at__isnull=True)),
    )
    status_counts = {
        "submitted": request_counts["submitted"],
        "in_review": request_counts["in_review"],
        "registered": request_counts["registered"],
        "rejected": request_counts["rejected"],
    }
    context = {
        "profile": profile,
        "profile_completion": _profile_completion(profile),
        "request_total": request_counts["total"],
        "request_status_counts": status_counts,
        "recent_requests": request_qs.order_by("-submitted_at", "-pk")[:5],
        "notice_total": delivery_counts["total"],
        "unread_notice_total": delivery_counts["unread"],
        "today": timezone.localdate(),
    }
    return render(request, "members/lawyer_portal_dashboard.html", context)


@login_required(login_url="accounts:lawyer_login")
def profile(request):
    member_profile = _member_profile(request.user)
    photo_edit_window = ProfilePhotoEditWindow.active_now()
    photo_edit_open = photo_edit_window is not None
    educations = member_profile.educations.all().order_by(
        "-graduation_date", "-pk"
    )

    transfers = member_profile.transfers.all().order_by(
        "-transfer_date", "-pk")
    if request.method == "POST":
        form = LawyerProfileForm(
            request.POST,
            request.FILES,
            instance=member_profile,
            allow_profile_photo=photo_edit_open,
        )
        if form.is_valid():
            photo_upload_attempted = bool(request.FILES.get("profile_photo"))
            form.save()
            if photo_upload_attempted and not photo_edit_open:
                messages.warning(
                    request,
                    "سایر اطلاعات پروفایل ذخیره شد؛ تغییر تصویر فقط در بازه‌های اعلام‌شده کانون امکان‌پذیر است.",
                )
            else:
                messages.success(request, "اطلاعات قابل ویرایش پروفایل ذخیره شد.")
            return redirect("accounts:lawyer_profile")
        messages.error(request, "لطفاً خطاهای فرم را بررسی کنید.")
    else:
        form = LawyerProfileForm(
            instance=member_profile,
            initial={"email": request.user.email},
            allow_profile_photo=photo_edit_open,
        )

    return render(request, "members/lawyer_profile.html", {
        "profile": member_profile,
        "form": form,
        "profile_completion": _profile_completion(member_profile),
        "photo_edit_open": photo_edit_open,
        "photo_edit_window": photo_edit_window,
        "educations" : educations,
        "transfers" : transfers,
    })


@login_required(login_url="accounts:lawyer_login")
def profile_photo(request):
    member_profile = _member_profile(request.user)
    if not member_profile.profile_photo:
        raise Http404("تصویر پروفایل ثبت نشده است.")
    try:
        file_handle = member_profile.profile_photo.open("rb")
    except (OSError, ValueError):
        raise Http404("تصویر پروفایل پیدا نشد.")
    content_type = "image/jpeg"
    suffix = member_profile.profile_photo.name.lower().rsplit(".", 1)[-1]
    if suffix == "png":
        content_type = "image/png"
    elif suffix == "webp":
        content_type = "image/webp"
    response = FileResponse(file_handle, content_type=content_type)
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["X-Content-Type-Options"] = "nosniff"
    return response
