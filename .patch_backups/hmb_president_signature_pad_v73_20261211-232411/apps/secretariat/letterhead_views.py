"""Official letterhead settings, searchable archive, and audited reopening."""
import mimetypes

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_http_methods, require_POST


from .confidentiality import filter_visible_content_deliveries
from .letter_archive_services import (
    archive_letter,
    can_manage_letter_archive,
    letter_ready_for_archive,
    reopen_archived_letter,
)
from .models import AssociationLetterheadSettings, Delivery, Letter
from .workflow_services import manageable_associations, require_workflow_manager
from .views import (
    _active_memberships,
    _require_active_staff,
    _visible_delivery_details,
)


class AssociationLetterheadSettingsForm(forms.ModelForm):
    signature_image = forms.ImageField(
        label="تصویر امضای رسمی رئیس",
        required=False,
        widget=forms.FileInput(attrs={"class": "form-control", "accept": "image/png,image/jpeg,image/webp"}),
        help_text="PNG، JPG یا WEBP؛ حداکثر ۲ مگابایت. فایل خصوصی نگهداری می‌شود.",
    )
    seal_image = forms.ImageField(
        label="تصویر مهر کانون",
        required=False,
        widget=forms.FileInput(attrs={"class": "form-control", "accept": "image/png,image/jpeg,image/webp"}),
        help_text="اختیاری؛ PNG، JPG یا WEBP؛ حداکثر ۲ مگابایت.",
    )

    class Meta:
        model = AssociationLetterheadSettings
        fields = ("association", "president_name", "president_title", "signature_image", "seal_image")
        widgets = {
            "association": forms.Select(attrs={"class": "form-select"}),
            "president_name": forms.TextInput(attrs={"class": "form-control"}),
            "president_title": forms.TextInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["association"].queryset = manageable_associations(user)
        self.fields["president_name"].required = True
        self.fields["president_title"].required = True
        self.fields["signature_image"].widget.attrs["class"] = "form-control"
        self.fields["seal_image"].widget.attrs["class"] = "form-control"

    def clean(self):
        cleaned = super().clean()
        for field_name in ("signature_image", "seal_image"):
            image = cleaned.get(field_name)
            if image:
                if getattr(image, "size", 0) > 2 * 1024 * 1024:
                    self.add_error(field_name, "حجم هر تصویر حداکثر ۲ مگابایت است.")
                detected = getattr(getattr(image, "image", None), "format", None)
                if detected and detected.upper() not in ("PNG", "JPEG", "WEBP"):
                    self.add_error(field_name, "فقط تصویر PNG، JPG یا WEBP پذیرفته می‌شود.")
        signature = cleaned.get("signature_image") or getattr(self.instance, "signature_image", None)
        seal = cleaned.get("seal_image") or getattr(self.instance, "seal_image", None)
        if not signature and not seal:
            self.add_error("signature_image", "حداقل تصویر امضای رئیس یا مهر کانون باید بارگذاری شود.")
        return cleaned


class ReopenArchivedLetterForm(forms.Form):
    reason = forms.CharField(
        label="علت بازگشایی",
        min_length=5,
        max_length=2000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}),
    )


def _visible_letters(user):
    visible_letter_ids = filter_visible_content_deliveries(
        user, _visible_delivery_details(user)
    ).values("letter_id")
    return (
        Letter.objects.filter(
            association_id__in=_active_memberships(user).values("association_id"),
            pk__in=visible_letter_ids,
            status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED, Letter.Status.CANCELED),
            registered_at__isnull=False,
            registration_number__gt="",
        )
        .select_related("association", "origin_unit", "registered_by", "archived_by", "previous_letter")
        .defer("body")
        .distinct()
    )


def _apply_letter_query(queryset, request):
    query = (request.GET.get("q") or "").strip()[:200]
    direction = (request.GET.get("direction") or "").strip()
    status = (request.GET.get("status") or "").strip()
    date_from = (request.GET.get("date_from") or "").strip()
    date_to = (request.GET.get("date_to") or "").strip()
    if direction in Letter.Direction.values:
        queryset = queryset.filter(direction=direction)
    if status in Letter.Status.values:
        queryset = queryset.filter(status=status)
    parsed_from = parse_date(date_from) if date_from else None
    parsed_to = parse_date(date_to) if date_to else None
    if parsed_from:
        queryset = queryset.filter(registered_at__date__gte=parsed_from)
    if parsed_to:
        queryset = queryset.filter(registered_at__date__lte=parsed_to)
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
    return queryset


@login_required
@require_http_methods(["GET"])
def archived_letters(request):
    _require_active_staff(request.user)
    queryset = _visible_letters(request.user).filter(status=Letter.Status.ARCHIVED)
    queryset = _apply_letter_query(queryset, request)
    page_obj = Paginator(queryset.order_by("-archived_at", "-registered_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )
    for letter in page_obj.object_list:
        letter.can_reopen = can_manage_letter_archive(user=request.user, letter=letter)
    return render(request, "secretariat/archived_letter_registry.html", {
        "page_obj": page_obj,
        "title": "بایگانی مکاتبات",
        "query": request.GET.get("q", ""),
        "direction": request.GET.get("direction", ""),
    })


@login_required
@require_http_methods(["GET"])
def letter_search(request):
    _require_active_staff(request.user)
    queryset = _apply_letter_query(_visible_letters(request.user), request)
    page_obj = Paginator(queryset.order_by("-registered_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )
    return render(request, "secretariat/letter_search.html", {
        "page_obj": page_obj,
        "query": request.GET.get("q", ""),
        "direction": request.GET.get("direction", ""),
        "status": request.GET.get("status", ""),
    })


@login_required
@require_http_methods(["GET", "POST"])
def letterhead_settings(request):
    """Only association president/internal manager can change official identity assets."""
    associations = manageable_associations(request.user)
    if not associations.exists():
        raise PermissionDenied("فقط رئیس کانون یا مدیر داخلی مجاز به تنظیم سربرگ رسمی است.")

    raw_association_id = (
        request.POST.get("association") if request.method == "POST"
        else request.GET.get("association")
    )
    selected_association = associations.filter(pk=raw_association_id).first() if raw_association_id else associations.first()
    if selected_association is None:
        raise PermissionDenied("کانون انتخاب‌شده در محدوده مدیریت شما نیست.")
    require_workflow_manager(user=request.user, association=selected_association)
    instance = AssociationLetterheadSettings.objects.filter(association=selected_association).first()

    if request.method == "POST":
        form = AssociationLetterheadSettingsForm(
            request.POST, request.FILES, user=request.user, instance=instance
        )
        if form.is_valid():
            obj = form.save(commit=False)
            obj.association = selected_association
            obj.updated_by = request.user
            try:
                obj.full_clean()
                obj.save()
            except ValidationError as exc:
                for message in exc.messages:
                    form.add_error(None, message)
            else:
                messages.success(
                    request,
                    "تنظیمات سربرگ ذخیره شد. نامه‌هایی که از این پس ثبت نهایی می‌شوند، نسخه فعلی امضا و مهر را دریافت می‌کنند؛ سوابق قبلی تغییر نمی‌کنند.",
                )
                return redirect(f"{reverse('secretariat:letterhead_settings')}?association={selected_association.pk}")
    else:
        form = AssociationLetterheadSettingsForm(
            user=request.user,
            instance=instance,
            initial={"association": selected_association},
        )
    return render(request, "secretariat/letterhead_settings.html", {
        "form": form,
        "settings_object": instance,
        "selected_association": selected_association,
        "has_signature": bool(instance and instance.signature_image),
        "has_seal": bool(instance and instance.seal_image),
    })


@login_required
@require_POST
def letter_archive(request, pk):
    _require_active_staff(request.user)
    letter = get_object_or_404(_visible_letters(request.user), pk=pk, status=Letter.Status.REGISTERED)
    try:
        archive_letter(letter_id=letter.pk, actor=request.user)
    except (ValidationError, PermissionDenied) as exc:
        if isinstance(exc, PermissionDenied):
            raise
        for message in exc.messages:
            messages.error(request, message)
        return redirect("secretariat:letter_detail", pk=pk)
    messages.success(request, "نامه با ثبت رویداد ممیزی به بایگانی نهایی منتقل شد.")
    return redirect("secretariat:letter_detail", pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def letter_reopen(request, pk):
    _require_active_staff(request.user)
    letter = get_object_or_404(_visible_letters(request.user), pk=pk, status=Letter.Status.ARCHIVED)
    if request.method == "POST":
        form = ReopenArchivedLetterForm(request.POST)
        if form.is_valid():
            try:
                reopened_letter, delivery = reopen_archived_letter(
                    letter_id=letter.pk, actor=request.user, reason=form.cleaned_data["reason"]
                )
            except (ValidationError, PermissionDenied) as exc:
                if isinstance(exc, PermissionDenied):
                    raise
                for message in exc.messages:
                    form.add_error(None, message)
            else:
                messages.success(request, "نامه قبلی بدون ایجاد نسخه تکراری بازگشایی و به کارتابل واحد مسئول ارجاع شد.")
                return redirect("secretariat:delivery_detail", pk=delivery.pk)
    else:
        form = ReopenArchivedLetterForm()
    return render(request, "secretariat/letter_reopen.html", {"letter": letter, "form": form})


@login_required
def letter_signature_asset(request, pk, asset):
    """Stream a private immutable signature/stamp only to users who can see the letter."""
    _require_active_staff(request.user)
    if asset not in ("signature", "seal"):
        raise Http404
    letter = get_object_or_404(
        _visible_letters(request.user).filter(direction=Letter.Direction.OUTGOING), pk=pk
    )
    field = letter.president_signature_snapshot if asset == "signature" else letter.president_seal_snapshot
    if not field:
        raise Http404
    try:
        stream = field.storage.open(field.name, "rb")
    except (FileNotFoundError, OSError, ValueError):
        raise Http404
    content_type = mimetypes.guess_type(field.name)[0] or "application/octet-stream"
    if content_type not in ("image/png", "image/jpeg", "image/webp"):
        stream.close()
        raise Http404
    response = FileResponse(stream, content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = "inline"
    return response
