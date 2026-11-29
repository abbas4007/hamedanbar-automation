from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from .models import OnlineRequest
from .online_request_correction_services import return_online_request_for_correction
from .online_request_views import _show_errors, _visible_requests


@login_required
@require_POST
def return_for_correction(request, pk):
    online_request = get_object_or_404(_visible_requests(request.user), pk=pk)
    try:
        return_online_request_for_correction(
            request_id=online_request.pk,
            actor=request.user,
            reason=request.POST.get("reason", ""),
            request=request,
        )
        messages.success(request, "درخواست برای رفع نقص به وکیل بازگردانده شد.")
    except (ValidationError, PermissionDenied) as exc:
        _show_errors(request, exc)
    return redirect("secretariat:online_request_detail", pk=pk)
