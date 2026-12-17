from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.organizations.models import UnitAssignment

from .letter_registry_forms import LetterDispatchForm, LetterRegistryFilterForm
from .models import Letter
from .views import _active_assignments, _active_memberships, _require_active_staff, _visible_delivery_details
from .confidentiality import filter_visible_content_deliveries

PAGE_SIZE = 25
REGISTERED_STATUSES = (
    Letter.Status.REGISTERED,
    Letter.Status.ARCHIVED,
    Letter.Status.CANCELED,
)


def _visible_registered_letters(user, direction):
    """Return unique registered letters visible through the user's deliveries.

    The registry deliberately starts from the existing delivery visibility
    policy. It never grants access merely because a letter belongs to an
    association the user is associated with.
    """
    visible_letter_ids = filter_visible_content_deliveries(
        user,
        _visible_delivery_details(user),
    ).values("letter_id")
    visible_association_ids = _active_memberships(user).values("association_id")
    return (
        Letter.objects.filter(
            association_id__in=visible_association_ids,
            pk__in=visible_letter_ids,
            direction=direction,
            status__in=REGISTERED_STATUSES,
            registered_at__isnull=False,
            registration_number__gt="",
        )
        .select_related(
            "association",
            "origin_unit",
            "created_by",
            "registered_by",
            "dispatched_by",
            "previous_letter",
        )
        .defer("body")
    )


def _registry(request, direction):
    _require_active_staff(request.user)
    form = LetterRegistryFilterForm(request.GET or None)
    queryset = _visible_registered_letters(request.user, direction)

    if form.is_valid():
        data = form.cleaned_data
        query = data.get("q") or ""
        status = data.get("status") or ""
        dispatch_status = data.get("dispatch_status") or ""
        date_from = data.get("date_from")
        date_to = data.get("date_to")

        if status:
            queryset = queryset.filter(status=status)
        if direction == Letter.Direction.OUTGOING and dispatch_status == "pending":
            queryset = queryset.filter(dispatch_date__isnull=True)
        elif direction == Letter.Direction.OUTGOING and dispatch_status == "dispatched":
            queryset = queryset.filter(dispatch_date__isnull=False)
        if date_from:
            queryset = queryset.filter(registered_at__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(registered_at__date__lte=date_to)
        if query:
            queryset = queryset.filter(
                Q(subject__icontains=query)
                | Q(registration_number__icontains=query)
                | Q(sender_name__icontains=query)
                | Q(sender_reference_number__icontains=query)
                | Q(recipient_name__icontains=query)
                | Q(recipient_organization__icontains=query)
                | Q(recipient_department__icontains=query)
                | Q(recipient_address__icontains=query)
                | Q(dispatch_tracking_number__icontains=query)
                | Q(origin_unit__name__icontains=query)
            )

    page_obj = Paginator(
        queryset.order_by("-registered_at", "-pk"), PAGE_SIZE
    ).get_page(request.GET.get("page"))

    assignments = _active_assignments(request.user).filter(
        role=UnitAssignment.Role.UNIT_MANAGER
    )
    managed_unit_ids = set(assignments.values_list("unit_id", flat=True))
    secretariat_manager_association_ids = set(
        assignments.filter(unit__code__iexact="secretariat").values_list(
            "membership__association_id", flat=True
        )
    )
    for letter in page_obj.object_list:
        letter.can_dispatch = (
            direction == Letter.Direction.OUTGOING
            and letter.status == Letter.Status.REGISTERED
            and letter.dispatch_date is None
            and (
                letter.origin_unit_id in managed_unit_ids
                or letter.association_id in secretariat_manager_association_ids
            )
        )

    is_outgoing = direction == Letter.Direction.OUTGOING
    return render(
        request,
        "secretariat/letter_registry.html",
        {
            "page_obj": page_obj,
            "form": form,
            "direction": direction,
            "is_outgoing": is_outgoing,
            "title": "دفتر نامه‌های صادره" if is_outgoing else "دفتر نامه‌های وارده",
            "pagination_label": (
                "صفحه‌بندی دفتر نامه‌های صادره"
                if is_outgoing
                else "صفحه‌بندی دفتر نامه‌های وارده"
            ),
        },
    )




@login_required
def archived_letters(request):
    """Show archived incoming and outgoing letters within the user's visibility scope."""
    _require_active_staff(request.user)
    visible_letter_ids = filter_visible_content_deliveries(
        request.user, _visible_delivery_details(request.user)
    ).values("letter_id")
    visible_association_ids = _active_memberships(request.user).values("association_id")
    queryset = (
        Letter.objects.filter(
            association_id__in=visible_association_ids,
            pk__in=visible_letter_ids,
            status=Letter.Status.ARCHIVED,
            registered_at__isnull=False,
            registration_number__gt="",
        )
        .select_related(
            "association", "origin_unit", "created_by", "registered_by",
            "dispatched_by", "previous_letter",
        )
        .defer("body")
    )

    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(subject__icontains=query)
            | Q(registration_number__icontains=query)
            | Q(sender_name__icontains=query)
            | Q(sender_reference_number__icontains=query)
            | Q(recipient_name__icontains=query)
            | Q(recipient_organization__icontains=query)
            | Q(recipient_department__icontains=query)
            | Q(recipient_title__icontains=query)
            | Q(beneficiary_name__icontains=query)
            | Q(beneficiary_license_number__icontains=query)
            | Q(origin_unit__name__icontains=query)
        )

    page_obj = Paginator(
        queryset.order_by("-registered_at", "-pk"), PAGE_SIZE
    ).get_page(request.GET.get("page"))
    return render(
        request,
        "secretariat/archived_letters.html",
        {"page_obj": page_obj, "query": query, "title": "بایگانی مکاتبات"},
    )


@login_required
def incoming_letters(request):
    return _registry(request, Letter.Direction.INCOMING)


@login_required
def outgoing_letters(request):
    return _registry(request, Letter.Direction.OUTGOING)



@login_required
def search_previous_letters(request):
    "Search both incoming and outgoing registers within the caller's visibility scope."
    _require_active_staff(request.user)
    association_id = (request.GET.get("association_id") or "").strip()
    query = (request.GET.get("q") or "").strip()[:200]
    if len(query) < 2 or not association_id.isdigit():
        return JsonResponse({"results": []})
    if not _active_memberships(request.user).filter(association_id=int(association_id)).exists():
        raise PermissionDenied("به این کانون دسترسی ندارید.")

    incoming_ids = _visible_registered_letters(
        request.user, Letter.Direction.INCOMING
    ).filter(association_id=int(association_id)).values_list("pk", flat=True)
    outgoing_ids = _visible_registered_letters(
        request.user, Letter.Direction.OUTGOING
    ).filter(association_id=int(association_id)).values_list("pk", flat=True)
    queryset = Letter.objects.filter(
        Q(pk__in=incoming_ids) | Q(pk__in=outgoing_ids),
        association_id=int(association_id),
        direction__in=(Letter.Direction.INCOMING, Letter.Direction.OUTGOING),
        status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED),
        registered_at__isnull=False,
    ).filter(
        Q(registration_number__icontains=query)
        | Q(subject__icontains=query)
        | Q(sender_name__icontains=query)
        | Q(sender_reference_number__icontains=query)
        | Q(recipient_name__icontains=query)
        | Q(recipient_organization__icontains=query)
    ).order_by("-registered_at", "-pk")[:30]

    results = []
    for item in queryset:
        direction_label = item.get_direction_display()
        results.append({
            "id": item.pk,
            "direction": item.direction,
            "direction_label": direction_label,
            "registration_number": item.registration_number,
            "subject": item.subject,
            "label": f"{item.registration_number} — {item.subject} ({direction_label})",
        })
    return JsonResponse({"results": results})

def _can_dispatch(user, letter):
    assignments = _active_assignments(user).filter(
        role=UnitAssignment.Role.UNIT_MANAGER,
        membership__association_id=letter.association_id,
    )
    return assignments.filter(
        Q(unit_id=letter.origin_unit_id)
        | Q(unit__code__iexact="secretariat")
    ).exists()


@login_required
@require_http_methods(["GET", "POST"])
def dispatch_outgoing_letter(request, pk):
    _require_active_staff(request.user)
    visible_letter_ids = filter_visible_content_deliveries(
        request.user,
        _visible_delivery_details(request.user),
    ).values("letter_id")

    letter = get_object_or_404(
        Letter.objects.select_related("association", "origin_unit", "dispatched_by"),
        pk=pk,
        pk__in=visible_letter_ids,
        direction=Letter.Direction.OUTGOING,
        status=Letter.Status.REGISTERED,
        registered_at__isnull=False,
    )
    if not _can_dispatch(request.user, letter):
        raise PermissionDenied("ثبت ارسال نامه صادره فقط برای مسئول واحد صادرکننده یا مسئول دبیرخانه مجاز است.")
    if letter.dispatch_date is not None:
        messages.info(request, "برای این نامه قبلاً اطلاعات ارسال ثبت شده است.")
        return redirect("secretariat:outgoing_letters")

    form = LetterDispatchForm(request.POST or None, letter=letter)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                locked = Letter.objects.select_for_update().get(pk=letter.pk)
                if locked.dispatch_date is not None:
                    raise ValidationError("اطلاعات ارسال این نامه قبلاً توسط کاربر دیگری ثبت شده است.")
                if not _can_dispatch(request.user, locked):
                    raise PermissionDenied("مجوز ثبت ارسال این نامه را ندارید.")

                data = form.cleaned_data
                locked.recipient_name = data["recipient_name"].strip()
                locked.recipient_organization = data["recipient_organization"].strip()
                locked.recipient_department = data["recipient_department"].strip()
                locked.recipient_address = data["recipient_address"].strip()
                locked.dispatch_date = data["dispatch_date"]
                locked.dispatch_method = data["dispatch_method"]
                locked.dispatch_tracking_number = data["dispatch_tracking_number"].strip()
                locked.dispatched_by = request.user
                locked.full_clean()
                locked.save(
                    update_fields=(
                        "recipient_name",
                        "recipient_organization",
                        "recipient_department",
                        "recipient_address",
                        "dispatch_date",
                        "dispatch_method",
                        "dispatch_tracking_number",
                        "dispatched_by",
                        "updated_at",
                    )
                )
        except ValidationError as exc:
            if hasattr(exc, "message_dict"):
                for field, errors in exc.message_dict.items():
                    for error in errors:
                        form.add_error(field if field in form.fields else None, error)
            else:
                form.add_error(None, exc)
        else:
            messages.success(request, "اطلاعات ارسال نامه صادره با موفقیت ثبت شد.")
            return redirect("secretariat:outgoing_letters")

    return render(
        request,
        "secretariat/letter_dispatch_form.html",
        {"letter": letter, "form": form},
    )


@login_required
def print_outgoing_letter(request, pk):
    """Render a branded A4 copy of an outgoing letter within existing visibility policy."""
    _require_active_staff(request.user)
    letter = get_object_or_404(
        _visible_registered_letters(request.user, Letter.Direction.OUTGOING)
        .filter(status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED))
        .defer(None)
        .select_related("association", "origin_unit", "previous_letter", "registered_by"),
        pk=pk,
    )
    from .rich_text import sanitize_rich_html

    response = render(request, "secretariat/outgoing_letter_print.html", {
        "letter": letter,
        "clean_body": sanitize_rich_html(letter.body),
        "attachments": letter.attachments.all(),
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
