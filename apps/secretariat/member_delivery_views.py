from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.members.models import MemberProfile
from apps.accounts.managers import MEMBERS_GROUP_NAME
from apps.members.utils import member_profile_search_q, normalize_member_search_query

from .member_delivery_forms import SendToMemberForm
from .member_delivery_services import send_registered_letter_to_member
from .models import Letter
from .views import (
    _active_assignments,
    _get_visible_delivery,
    _request_metadata,
    _show_validation_error,
)


def _get_sendable_delivery(request, pk):
    """Apply exactly the same delivery/role checks to form and AJAX search."""
    delivery = _get_visible_delivery(request.user, pk)

    if not delivery.recipient_unit_id:
        raise PermissionDenied("ارسال ابلاغ به عضو فقط از کارتابل واحد دبیرخانه مجاز است.")
    if delivery.recipient_unit.code.casefold() != "secretariat":
        raise PermissionDenied("این عملیات فقط در واحد دبیرخانه قابل انجام است.")

    has_active_secretariat_assignment = _active_assignments(request.user).filter(
        unit_id=delivery.recipient_unit_id
    ).exists()
    if not has_active_secretariat_assignment:
        raise PermissionDenied("برای ارسال ابلاغ، انتساب فعال به واحد دبیرخانه لازم است.")

    return delivery


@login_required
@require_GET
def search_members(request, pk):
    """Return a small, permission-checked set of member matches for the picker."""
    delivery = _get_sendable_delivery(request, pk)
    if delivery.letter.status != Letter.Status.REGISTERED:
        return JsonResponse(
            {"results": [], "detail": "ابتدا نامه باید ثبت نهایی شده باشد."},
            status=409,
        )

    query = normalize_member_search_query(request.GET.get("q"))
    if len(query) < 2:
        return JsonResponse({"results": []})

    queryset = (
        MemberProfile.objects.filter(
            user__is_active=True,
            user__groups__name=MEMBERS_GROUP_NAME,
        )
        .select_related("user")
        .order_by("last_name", "first_name", "license_number", "pk")
    )

    # Every name token must match at least one name/username field. This makes
    # searches such as "وکیل دوم" work even when first/last names are separate.
    name_query = Q()
    for token in query.split():
        name_query &= (
                Q(first_name__icontains = token)
                | Q(last_name__icontains = token)
                | Q(user__username__icontains = token)
        )

    # Keep identifier searches independent from name-token matching.
    # Mobile is included because the picker help text and search behavior
    # advertise it as a supported lookup field.
    queryset = queryset.filter(
        member_profile_search_q(query)
        | name_query
        | Q(user__mobile__icontains=query)
    )

    results = []
    for profile in queryset[:12]:
        user = profile.user

        full_name = (
                        f"{(profile.first_name or '').strip()} "
                        f"{(profile.last_name or '').strip()}"
                    ).strip() or user.get_username()

        official_number = profile.license_number or ""
        results.append(
            {
                "id": profile.pk,
                "name": full_name,
                "license_number": official_number,
                # Temporary aliases for any cached/older picker clients.
                "membership_number": official_number,
                "case_number": official_number,
                "member_type": profile.get_member_type_display(),
            }
        )

    response = JsonResponse({"results": results, "count": len(results)})
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def send_to_member(request, pk):
    """Staff-facing form: send a registered secretariat letter to one member."""
    delivery = _get_sendable_delivery(request, pk)

    if delivery.letter.status != Letter.Status.REGISTERED:
        messages.error(request, "برای ارسال ابلاغ، ابتدا نامه باید ثبت نهایی شده باشد.")
        return redirect("secretariat:delivery_detail", pk=delivery.pk)

    if request.method == "POST":
        form = SendToMemberForm(request.POST)
        if form.is_valid():
            try:
                child = send_registered_letter_to_member(
                    parent_delivery_id=delivery.pk,
                    member_profile_id=form.cleaned_data["member_profile"].pk,
                    actor=request.user,
                    internal_note=form.cleaned_data["internal_note"],
                    **_request_metadata(request),
                )
                messages.success(request, "ابلاغ با موفقیت در کارتابل عضو قرار گرفت.")
                return redirect("secretariat:delivery_detail", pk=child.pk)
            except ValidationError as exc:
                _show_validation_error(request, exc)
            except IntegrityError:
                messages.error(request, "ارسال تکراری است یا اطلاعات هم‌زمان تغییر کرده است.")
    else:
        form = SendToMemberForm()

    return render(
        request,
        "secretariat/member_send_form.html",
        {
            "form": form,
            "delivery": delivery,
            "title": "ارسال ابلاغ به وکیل یا کارآموز",
            "cancel_url": reverse("secretariat:delivery_detail", args=(delivery.pk,)),
            "member_search_url": reverse("secretariat:member_search", args=(delivery.pk,)),
        },
    )
