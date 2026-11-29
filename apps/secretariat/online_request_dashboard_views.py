"""Scoped operational dashboard for the secretariat online-request queue."""
from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import render
from django.utils import timezone

from .models import OnlineRequest, OnlineRequestEvent
from .online_request_views import _visible_requests


def _latest_event_time(event_types):
    """Return a correlated timestamp for the latest event entering a queue."""
    latest_event = Subquery(
        OnlineRequestEvent.objects.filter(
            online_request_id=OuterRef("pk"),
            event_type__in=event_types,
        )
        .order_by("-occurred_at", "-pk")
        .values("occurred_at")[:1]
    )
    # Older rows may predate detailed events; retain a deterministic fallback.
    return Coalesce(latest_event, F("submitted_at"))


@login_required
def online_request_dashboard(request):
    """Show queue health using exactly the same access scope as the request list."""
    queryset = _visible_requests(request.user)

    grouped_statuses = queryset.order_by().values("status").annotate(total=Count("pk"))
    status_count_map = {row["status"]: row["total"] for row in grouped_statuses}
    total_count = queryset.count()

    status_rows = []
    for value, label in OnlineRequest.Status.choices:
        count = status_count_map.get(value, 0)
        status_rows.append(
            {
                "value": value,
                "label": label,
                "count": count,
                "percent": round((count * 100 / total_count), 1) if total_count else 0,
            }
        )

    now = timezone.localtime(timezone.now())
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow_start = today_start + timedelta(days=1)
    seven_days_ago = now - timedelta(days=7)

    today_count = queryset.filter(
        submitted_at__gte=today_start,
        submitted_at__lt=tomorrow_start,
    ).count()
    last_seven_days_count = queryset.filter(submitted_at__gte=seven_days_ago).count()

    staff_waiting_statuses = (
        OnlineRequest.Status.SUBMITTED,
        OnlineRequest.Status.IN_REVIEW,
    )
    staff_waiting = (
        queryset.filter(status__in=staff_waiting_statuses)
        .annotate(
            queue_entered_at=_latest_event_time(
                (
                    OnlineRequestEvent.Type.SUBMITTED,
                    OnlineRequestEvent.Type.REVIEW_STARTED,
                    OnlineRequestEvent.Type.CORRECTION_SUBMITTED,
                )
            )
        )
        .order_by("queue_entered_at", "pk")
    )
    lawyer_waiting = (
        queryset.filter(status=OnlineRequest.Status.RETURNED)
        .annotate(
            queue_entered_at=_latest_event_time((OnlineRequestEvent.Type.RETURNED,))
        )
        .order_by("queue_entered_at", "pk")
    )

    context = {
        "total_count": total_count,
        "status_rows": status_rows,
        "today_count": today_count,
        "last_seven_days_count": last_seven_days_count,
        "staff_waiting_count": staff_waiting.count(),
        "lawyer_waiting_count": lawyer_waiting.count(),
        "oldest_staff_waiting": staff_waiting[:8],
        "oldest_lawyer_waiting": lawyer_waiting[:8],
        "recent_requests": queryset.order_by("-submitted_at", "-pk")[:10],
    }
    return render(
        request,
        "secretariat/online_request_dashboard.html",
        context,
    )
