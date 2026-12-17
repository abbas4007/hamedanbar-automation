from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from .online_request_views import _show_errors, _visible_requests
from .online_request_forms import OnlineRequestEmployeeReportForm, OnlineRequestPresidentDecisionForm
from .online_request_action_services import (
    submit_online_request_employee_report,
    decide_online_request_as_president,
)


@login_required
@require_POST
def submit_employee_report(request, pk):
    online_request = get_object_or_404(_visible_requests(request.user), pk=pk)
    form = OnlineRequestEmployeeReportForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("secretariat:online_request_detail", pk=pk)
    try:
        submit_online_request_employee_report(
            request_id=online_request.pk,
            actor=request.user,
            body=form.cleaned_data["body"],
            request=request,
        )
    except (ValidationError, PermissionDenied) as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "گزارش ثبت شد و برای مسئول ارجاع‌دهنده ارسال شد.")
    return redirect("secretariat:online_request_detail", pk=pk)


@login_required
@require_POST
def president_decision(request, pk):
    online_request = get_object_or_404(_visible_requests(request.user), pk=pk)
    form = OnlineRequestPresidentDecisionForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("secretariat:online_request_detail", pk=pk)
    try:
        decide_online_request_as_president(
            request_id=online_request.pk,
            actor=request.user,
            decision=form.cleaned_data["decision"],
            body=form.cleaned_data["body"],
            request=request,
        )
    except (ValidationError, PermissionDenied) as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "تصمیم رئیس کانون با موفقیت ثبت شد.")
    return redirect("secretariat:online_request_detail", pk=pk)


# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
