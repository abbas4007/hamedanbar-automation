from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.secretariat.models import OnlineRequest

from .notification_models import MemberNotification
from .portal_views import _member_deliveries, _require_member


@login_required(login_url="accounts:lawyer_login")
def notifications_list(request):
    _require_member(request)
    queryset = MemberNotification.objects.filter(recipient=request.user).select_related(
        "delivery__letter",
        "online_request",
    )
    page_obj = Paginator(queryset.order_by("-created_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )
    return render(
        request,
        "members/lawyer_notifications.html",
        {
            "page_obj": page_obj,
            "unread_count": queryset.filter(read_at__isnull=True).count(),
        },
    )


@login_required(login_url="accounts:lawyer_login")
def open_notification(request, pk):
    _require_member(request)
    notification = get_object_or_404(
        MemberNotification.objects.filter(recipient=request.user),
        pk=pk,
    )

    # Re-check target ownership independently of the notification row.
    if notification.delivery_id:
        delivery = get_object_or_404(_member_deliveries(request.user), pk=notification.delivery_id)
        notification.mark_as_read()
        return redirect("accounts:lawyer_delivery_detail", pk=delivery.pk)

    if notification.online_request_id:
        online_request = get_object_or_404(
            OnlineRequest.objects.filter(member_profile__user_id=request.user.pk),
            pk=notification.online_request_id,
        )
        notification.mark_as_read()
        return redirect("accounts:lawyer_online_request_detail", pk=online_request.pk)

    raise Http404


@login_required(login_url="accounts:lawyer_login")
@require_POST
def mark_all_notifications_read(request):
    _require_member(request)
    MemberNotification.objects.filter(
        recipient=request.user,
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    return redirect("accounts:lawyer_notifications")
