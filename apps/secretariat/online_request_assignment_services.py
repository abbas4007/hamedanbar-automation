from django.db import transaction
from django.utils import timezone

from .online_request_models import (
    OnlineRequest,
    OnlineRequestEvent,
    OnlineRequestReceptionSetting,
)


def _get_active_receptionist_id(association_id):
    setting = (
        OnlineRequestReceptionSetting.objects
        .filter(association_id=association_id)
        .select_related("receptionist")
        .first()
    )
    if setting is None:
        return None

    # Re-check the live staff/Secretariat assignment every time. A setting can
    # outlive the employee's membership or unit assignment.
    from .access import active_online_request_reception_assignments

    if not active_online_request_reception_assignments(
        setting.receptionist,
        association_id=association_id,
    ).exists():
        return None

    return setting.receptionist_id


OPEN_REQUEST_STATUSES = (
    OnlineRequest.Status.SUBMITTED,
    OnlineRequest.Status.IN_REVIEW,
    OnlineRequest.Status.RETURNED,
)


def _record_assignment_event(
    online_request,
    event_type,
    *,
    actor=None,
    description="",
    previous_assignee_id=None,
    new_assignee_id=None,
):
    """Create an immutable assignment-history event."""

    return OnlineRequestEvent.objects.create(
        online_request=online_request,
        event_type=event_type,
        actor=actor,
        description=description,
        metadata={
            "previous_assignee_id": previous_assignee_id,
            "new_assignee_id": new_assignee_id,
            "association_id": online_request.association_id,
        },
    )



@transaction.atomic
def assign_online_request_to_current_receptionist(
    online_request,
    *,
    actor=None,
):
    """
    Assign an open online request to its association's configured receptionist.

    When no receptionist is configured, keep the request unassigned and
    record one pending-assignment event.
    """

    request_id = getattr(online_request, "pk", online_request)

    request = (
        OnlineRequest.objects
        .select_for_update(of=("self",))
        .select_related("assigned_to")
        .get(pk=request_id)
    )

    if (
        request.status not in OPEN_REQUEST_STATUSES
        or request.registered_letter_id is not None
        or request.current_unit_id is not None
    ):
        return request

    new_assignee_id = _get_active_receptionist_id(request.association_id)

    # No currently eligible receptionist: unassign stale ownership and keep
    # the request visible as pending work for the Secretariat.
    if new_assignee_id is None:
        previous_assignee_id = request.assigned_to_id

        if previous_assignee_id is not None:
            request.assigned_to_id = None
            request.assigned_at = None
            request.save(
                update_fields=("assigned_to", "assigned_at", "updated_at")
            )
            _record_assignment_event(
                request,
                OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
                actor=actor,
                description="مسئول پذیرش فعال برای این کانون تعیین نشده است؛ درخواست در انتظار تخصیص است.",
                previous_assignee_id=previous_assignee_id,
                new_assignee_id=None,
            )
        else:
            pending_exists = OnlineRequestEvent.objects.filter(
                online_request=request,
                event_type=OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
            ).exists()
            if not pending_exists:
                _record_assignment_event(
                    request,
                    OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
                    actor=actor,
                    description="درخواست در انتظار تعیین مسئول پذیرش است.",
                    previous_assignee_id=None,
                    new_assignee_id=None,
                )
        return request

    previous_assignee_id = request.assigned_to_id

    # No change is necessary.
    if previous_assignee_id == new_assignee_id:
        return request

    request.assigned_to_id = new_assignee_id
    request.assigned_at = timezone.now()

    request.save(
        update_fields=(
            "assigned_to",
            "assigned_at",
            "updated_at",
        )
    )

    if previous_assignee_id is None:
        event_type = OnlineRequestEvent.Type.ASSIGNED
        description = "درخواست به مسئول پذیرش کانون تخصیص داده شد."
    else:
        event_type = OnlineRequestEvent.Type.REASSIGNED
        description = "مسئول پذیرش این درخواست تغییر کرد."

    _record_assignment_event(
        request,
        event_type,
        actor=actor,
        description=description,
        previous_assignee_id=previous_assignee_id,
        new_assignee_id=new_assignee_id,
    )

    return request


@transaction.atomic
def sync_open_online_requests_for_association(
    association_id,
    *,
    actor=None,
):
    """Synchronize open requests using one receptionist lookup and batched reads."""
    new_assignee_id = _get_active_receptionist_id(association_id)

    requests = (
        OnlineRequest.objects.select_for_update(of=("self",))
        .filter(
            association_id=association_id,
            status__in=OPEN_REQUEST_STATUSES,
            registered_letter__isnull=True,
            current_unit__isnull=True,
        )
        .only(
            "pk",
            "association_id",
            "status",
            "registered_letter_id",
            "current_unit_id",
            "assigned_to_id",
            "assigned_at",
        )
        .order_by("pk")
    )

    pending_request_ids = set()
    if new_assignee_id is None:
        pending_request_ids = set(
            OnlineRequestEvent.objects.filter(
                online_request__association_id=association_id,
                online_request__status__in=OPEN_REQUEST_STATUSES,
                online_request__registered_letter__isnull=True,
                online_request__current_unit__isnull=True,
                event_type=OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
            ).values_list("online_request_id", flat=True)
        )

    updated_count = 0
    now = timezone.now()
    for online_request in requests.iterator(chunk_size=200):
        previous_assignee_id = online_request.assigned_to_id

        if previous_assignee_id == new_assignee_id:
            # When the association has no receptionist, ensure each still-
            # unassigned open request has one pending-assignment event.
            if new_assignee_id is None and online_request.pk not in pending_request_ids:
                _record_assignment_event(
                    online_request,
                    OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
                    actor=actor,
                    description="درخواست در انتظار تعیین مسئول پذیرش است.",
                    previous_assignee_id=None,
                    new_assignee_id=None,
                )
                pending_request_ids.add(online_request.pk)
            continue

        online_request.assigned_to_id = new_assignee_id
        online_request.assigned_at = now if new_assignee_id else None
        online_request.save(
            update_fields=("assigned_to", "assigned_at", "updated_at")
        )

        updated_count += 1

        if new_assignee_id is None:
            event = _record_assignment_event(
                online_request,
                OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
                actor=actor,
                description=(
                    "مسئول پذیرش فعال برای این کانون تعیین نشده است؛ "
                    "درخواست در انتظار تخصیص است."
                ),
                previous_assignee_id=previous_assignee_id,
                new_assignee_id=None,
            )
            pending_request_ids.add(online_request.pk)
        else:
            event_type = (
                OnlineRequestEvent.Type.ASSIGNED
                if previous_assignee_id is None
                else OnlineRequestEvent.Type.REASSIGNED
            )
            description = (
                "درخواست به مسئول پذیرش کانون تخصیص داده شد."
                if previous_assignee_id is None
                else "مسئول پذیرش این درخواست تغییر کرد."
            )
            event = _record_assignment_event(
                online_request,
                event_type,
                actor=actor,
                description=description,
                previous_assignee_id=previous_assignee_id,
                new_assignee_id=new_assignee_id,
            )
            # Preserve the event-driven notification behavior of the original
            # per-request flow. This is intentionally after the event commit is
            # handled by the surrounding transaction and notification service
            # uses its own deduplication semantics.
            from .notification_services import notify_secretariat_online_request_event
            notify_secretariat_online_request_event(event)

    return updated_count

