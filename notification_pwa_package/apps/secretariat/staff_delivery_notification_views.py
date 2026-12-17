from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.views.decorators.cache import never_cache
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.members.models import MemberProfile
from apps.organizations.models import StaffMembership

from .pwa_models import StaffDeliveryNotification


def _require_staff_notifications_access(user):
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied("حساب کاربری فعال نیست.")
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        raise PermissionDenied("این بخش فقط برای کارکنان کانون است.")
    if getattr(user, "is_superuser", False):
        return
    active_membership = StaffMembership.objects.filter(
        user_id=user.pk,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
        association__is_active=True,
    ).exists()
    if not active_membership:
        raise PermissionDenied("عضویت سازمانی فعال برای مشاهده اعلان‌های کارکنان ندارید.")


def _user_notifications(user):
    return StaffDeliveryNotification.objects.filter(recipient_id=user.pk).select_related("delivery")


@login_required
@never_cache
def notifications_list(request):
    _require_staff_notifications_access(request.user)
    queryset = _user_notifications(request.user)
    page_obj = Paginator(queryset.order_by("-created_at", "-pk"), 25).get_page(request.GET.get("page"))
    return render(request, "secretariat/staff_delivery_notifications.html", {
        "page_obj": page_obj,
        "unread_count": queryset.filter(read_at__isnull=True).count(),
    })


@login_required
@never_cache
def open_notification(request, pk):
    _require_staff_notifications_access(request.user)
    notification = get_object_or_404(_user_notifications(request.user), pk=pk)
    StaffDeliveryNotification.objects.filter(pk=notification.pk, recipient=request.user, read_at__isnull=True).update(read_at=timezone.now())
    # The delivery detail view performs its own current access-control check.
    return redirect("secretariat:delivery_detail", pk=notification.delivery_id)


@login_required
@never_cache
@require_POST
def mark_all_read(request):
    _require_staff_notifications_access(request.user)
    _user_notifications(request.user).filter(read_at__isnull=True).update(read_at=timezone.now())
    return redirect("secretariat:staff_delivery_notifications")
