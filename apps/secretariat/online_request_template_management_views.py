from __future__ import annotations

import json
import re

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.managers import MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile
from apps.organizations.models import StaffMembership

from .models import OnlineRequestTemplate


TRACKED_FIELDS = (
    "title", "category", "description", "default_subject", "body_template",
    "fields_schema", "required_documents", "is_active", "sort_order",
)


def _require_template_manager(user):
    """Only active global managers with an active bar-association membership."""
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied("حساب کاربری فعال نیست.")
    if user.is_superuser:
        return
    if MemberProfile.objects.filter(user_id=user.pk).exists():
        raise PermissionDenied("حساب وکیل یا کارآموز به مدیریت قالب درخواست‌ها دسترسی ندارد.")
    if not user.groups.filter(name=MANAGERS_GROUP_NAME).exists():
        raise PermissionDenied("فقط مدیران کانون مجاز به مدیریت قالب درخواست‌ها هستند.")
    if not StaffMembership.objects.filter(
        user=user,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
        association__is_active=True,
    ).exists():
        raise PermissionDenied("همکاری فعال با کانون برای این حساب پیدا نشد.")


class OnlineRequestTemplateManagementForm(forms.ModelForm):
    fields_schema_json = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"id": "id_fields_schema_json"}),
    )
    required_documents_text = forms.CharField(
        required=False,
        label="مدارک موردنیاز (هر مدرک در یک خط)",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4, "placeholder": "تصویر کارت عضویت\nمدرک مرتبط با درخواست"}),
    )
    expected_version = forms.IntegerField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = OnlineRequestTemplate
        fields = (
            "code", "title", "category", "description", "default_subject",
            "body_template", "is_active", "sort_order",
        )
        widgets = {
            "code": forms.TextInput(attrs={"class": "form-control", "dir": "ltr", "placeholder": "مثلاً change_address"}),
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 2}),
            "default_subject": forms.TextInput(attrs={"class": "form-control"}),
            "body_template": forms.Textarea(attrs={"class": "form-control font-monospace", "rows": 12, "dir": "auto"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-control", "min": 0}),
        }
        labels = {
            "code": "کد ثابت انگلیسی",
            "title": "عنوان نوع درخواست",
            "category": "دسته‌بندی",
            "description": "راهنمای نمایش به وکیل",
            "default_subject": "موضوع پیش‌فرض نامه",
            "body_template": "متن رسمی پیش‌فرض",
            "is_active": "این نوع درخواست فعال باشد",
            "sort_order": "ترتیب نمایش",
        }
        help_texts = {
            "code": "شناسه فنی یکتا؛ پس از ایجاد قابل تغییر نیست. فقط حروف کوچک انگلیسی، عدد و زیرخط.",
            "body_template": "متغیرهای قابل استفاده: [[member.full_name]]، [[member.license_number]]، [[member.national_code]]، [[member.mobile]]، [[today]] و [[field:نام_فیلد]].",
            "sort_order": "عدد کمتر، نمایش بالاتر.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fields_schema_json"].initial = json.dumps(
            self.instance.fields_schema or [], ensure_ascii=False
        )
        self.fields["required_documents_text"].initial = "\n".join(
            self.instance.required_documents or []
        )
        self.fields["expected_version"].initial = self.instance.version if self.instance.pk else ""
        if self.instance.pk:
            self.fields["code"].disabled = True

    def clean(self):
        cleaned = super().clean()
        raw_schema = cleaned.get("fields_schema_json", "") or "[]"
        try:
            schema = json.loads(raw_schema)
        except (TypeError, ValueError):
            self.add_error("fields_schema_json", "ساختار فیلدهای پویا معتبر نیست؛ صفحه را تازه‌سازی و دوباره تنظیم کنید.")
            schema = []
        if not isinstance(schema, list):
            self.add_error("fields_schema_json", "ساختار فیلدهای پویا باید آرایه باشد.")
            schema = []
        documents = [
            line.strip()
            for line in (cleaned.get("required_documents_text", "") or "").splitlines()
            if line.strip()
        ]
        # Model.clean() validates both JSON structures during ModelForm validation.
        self.instance.fields_schema = schema
        self.instance.required_documents = documents
        return cleaned

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().lower()
        if not self.instance.pk and not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", code):
            raise forms.ValidationError("کد باید با حرف انگلیسی کوچک شروع شود و فقط شامل حروف کوچک، عدد و زیرخط باشد.")
        return code


def _render_form(request, form, *, title, template=None):
    return render(request, "secretariat/management/online_request_template_form.html", {
        "form": form,
        "page_title": title,
        "editing": bool(template and template.pk),
        "template_obj": template,
    })


@login_required
def online_request_template_list(request):
    _require_template_manager(request.user)
    queryset = OnlineRequestTemplate.objects.all()
    search = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")
    category = request.GET.get("category", "")
    if search:
        queryset = queryset.filter(
            Q(title__icontains=search) | Q(code__icontains=search) | Q(description__icontains=search)
        )
    if status == "active":
        queryset = queryset.filter(is_active=True)
    elif status == "inactive":
        queryset = queryset.filter(is_active=False)
    valid_categories = {value for value, _label in OnlineRequestTemplate.Category.choices}
    if category in valid_categories:
        queryset = queryset.filter(category=category)
    paginator = Paginator(queryset, 25)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "secretariat/management/online_request_templates.html", {
        "page_obj": page_obj,
        "templates": page_obj.object_list,
        "search": search,
        "status": status,
        "category": category,
        "categories": OnlineRequestTemplate.Category.choices,
        "total_count": OnlineRequestTemplate.objects.count(),
        "active_count": OnlineRequestTemplate.objects.filter(is_active=True).count(),
        "inactive_count": OnlineRequestTemplate.objects.filter(is_active=False).count(),
    })


@login_required
def online_request_template_create(request):
    _require_template_manager(request.user)
    form = OnlineRequestTemplateManagementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        template = form.save(commit=False)
        try:
            template.full_clean()
            template.save()
        except ValidationError as exc:
            if hasattr(exc, "message_dict"):
                for field, errors in exc.message_dict.items():
                    target = field if field in form.fields else None
                    for error in errors:
                        form.add_error(target, error)
            else:
                form.add_error(None, exc)
        else:
            messages.success(request, "نوع درخواست جدید با موفقیت ایجاد شد.")
            return redirect("secretariat:online_request_template_list")
    return _render_form(request, form, title="افزودن نوع درخواست")


@login_required
def online_request_template_edit(request, pk):
    _require_template_manager(request.user)
    if request.method == "POST":
        with transaction.atomic():
            template = get_object_or_404(
                OnlineRequestTemplate.objects.select_for_update(), pk=pk
            )
            old_values = {field: getattr(template, field) for field in TRACKED_FIELDS}
            form = OnlineRequestTemplateManagementForm(request.POST, instance=template)
            submitted_version = request.POST.get("expected_version", "")
            if form.is_valid():
                if str(template.version) != submitted_version:
                    form.add_error(None, "این قالب در نشست دیگری تغییر کرده است. صفحه را تازه‌سازی کنید و تغییرات را دوباره اعمال کنید.")
                else:
                    updated = form.save(commit=False)
                    changed = any(old_values[field] != getattr(updated, field) for field in TRACKED_FIELDS)
                    updated.version = template.version + 1 if changed else template.version
                    try:
                        updated.full_clean()
                        updated.save()
                    except ValidationError as exc:
                        if hasattr(exc, "message_dict"):
                            for field, errors in exc.message_dict.items():
                                target = field if field in form.fields else None
                                for error in errors:
                                    form.add_error(target, error)
                        else:
                            form.add_error(None, exc)
                    else:
                        messages.success(request, "تغییرات قالب ذخیره شد." if changed else "قالب بدون تغییر باقی ماند.")
                        return redirect("secretariat:online_request_template_list")
    else:
        template = get_object_or_404(OnlineRequestTemplate, pk=pk)
        form = OnlineRequestTemplateManagementForm(instance=template)
    return _render_form(request, form, title="ویرایش نوع درخواست", template=template)


@login_required
@require_POST
def online_request_template_toggle(request, pk):
    _require_template_manager(request.user)
    with transaction.atomic():
        template = get_object_or_404(
            OnlineRequestTemplate.objects.select_for_update(), pk=pk
        )
        template.is_active = not template.is_active
        template.version += 1
        try:
            template.full_clean()
            template.save(update_fields=("is_active", "version", "updated_at"))
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            label = "فعال" if template.is_active else "غیرفعال"
            messages.success(request, f"نوع درخواست «{template.title}» {label} شد. سوابق قبلی حفظ شده‌اند.")
    return redirect("secretariat:online_request_template_list")
