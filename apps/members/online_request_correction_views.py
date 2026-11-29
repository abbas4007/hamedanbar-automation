from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from apps.secretariat.models import OnlineRequest
from apps.secretariat.online_request_correction_services import submit_online_request_correction

from .online_request_views import _member_profile


@login_required(login_url="accounts:lawyer_login")
@require_POST
def submit_correction(request, pk):
    profile = _member_profile(request.user)
    online_request = get_object_or_404(
        OnlineRequest.objects.filter(member_profile=profile),
        pk=pk,
    )
    try:
        submit_online_request_correction(
            request_id=online_request.pk,
            member_profile=profile,
            actor=request.user,
            response_text=request.POST.get("response", ""),
            files=request.FILES.getlist("attachments"),
            request=request,
        )
        messages.success(request, "پاسخ رفع نقص و مدارک تکمیلی با موفقیت ارسال شد.")
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
    except PermissionDenied:
        raise
    return redirect("accounts:lawyer_online_request_detail", pk=pk)
