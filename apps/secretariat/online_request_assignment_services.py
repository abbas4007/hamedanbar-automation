from django.db import transaction
from django.utils import timezone

from .online_request_models import (
    OnlineRequest,
    OnlineRequestEvent,
    OnlineRequestReceptionSetting,
)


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

    OnlineRequestEvent.objects.create(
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
        .select_for_update()
        .select_related("assigned_to")
        .get(pk=request_id)
    )

    if (
        request.status not in OPEN_REQUEST_STATUSES
        or request.registered_letter_id is not None
    ):
        return request

    setting = (
        OnlineRequestReceptionSetting.objects
        .filter(association_id=request.association_id)
        .select_related("receptionist")
        .first()
    )

    # No receptionist has been configured for this association.
    if setting is None:
        if request.assigned_to_id is None:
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
                )

        return request

    new_assignee_id = setting.receptionist_id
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
    """
    Synchronize all open requests with the association's current receptionist.

    Existing requests are reassigned when the receptionist changes.
    Registered and rejected requests are not modified.
    """

    request_ids = (
        OnlineRequest.objects
        .filter(
            association_id=association_id,
            status__in=OPEN_REQUEST_STATUSES,
            registered_letter__isnull=True,
        )
        .values_list("pk", flat=True)
    )

    updated_count = 0

    for request_id in request_ids.iterator():
        before = OnlineRequest.objects.only("assigned_to_id").get(
            pk=request_id
        )

        result = assign_online_request_to_current_receptionist(
            request_id,
            actor=actor,
        )

        if before.assigned_to_id != result.assigned_to_id :
            updated_count += 1

            assignment_event = (
                result.events
                .filter(
                    event_type__in = (
                        OnlineRequestEvent.Type.ASSIGNED,
                        OnlineRequestEvent.Type.REASSIGNED,
                    )
                )
                .order_by("-pk")
                .first()
            )

            if assignment_event :
                from .notification_services import (
                    notify_secretariat_online_request_event,
                )

                notify_secretariat_online_request_event(assignment_event)

    return updated_count