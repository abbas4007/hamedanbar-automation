from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .notification_models import SecretariatNotification
from .online_request_views import _visible_requests


def _visible_notifications(user):
    """Notifications whose requests remain visible to this active staff user."""
    visible_request_ids = _visible_requests(user).values("pk")
    return SecretariatNotification.objects.filter(
        recipient_id=user.pk,
        online_request_id__in=visible_request_ids,
    ).select_related("online_request")


@login_required
def notifications_list(request):
    queryset = _visible_notifications(request.user)
    page_obj = Paginator(queryset.order_by("-created_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )
    return render(
        request,
        "secretariat/online_request_notifications.html",
        {
            "page_obj": page_obj,
            "unread_count": queryset.filter(read_at__isnull=True).count(),
        },
    )


@login_required
def open_notification(request, pk):
    notification = get_object_or_404(_visible_notifications(request.user), pk=pk)
    if notification.read_at is None:
        SecretariatNotification.objects.filter(
            pk=notification.pk,
            recipient_id=request.user.pk,
            read_at__isnull=True,
        ).update(read_at=timezone.now())
    return redirect("secretariat:online_request_detail", pk=notification.online_request_id)


@login_required
@require_POST
def mark_all_notifications_read(request):
    visible_request_ids = _visible_requests(request.user).values("pk")
    SecretariatNotification.objects.filter(
        recipient_id=request.user.pk,
        online_request_id__in=visible_request_ids,
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    return redirect("secretariat:online_request_notifications")
