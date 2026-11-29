from __future__ import annotations

import base64
import binascii
import re
import struct
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from django import forms
from django.core.exceptions import ValidationError
from django.conf import settings

from apps.secretariat.rich_text import rich_html_has_text, sanitize_rich_html
from apps.secretariat.models import OnlineRequest


SIGNATURE_ATTACHMENT_NAME = "امضای وکیل.png"


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            return []
        files = data if isinstance(data, (list, tuple)) else [data]
        single_clean = super().clean
        return [single_clean(uploaded, initial) for uploaded in files]


class OnlineRequestSubmissionForm(forms.Form):
    request_type = forms.ChoiceField(
        label="نوع درخواست",
        choices=(("", "نوع درخواست را انتخاب کنید"), *OnlineRequest.RequestType.choices),
        required=True,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    subject = forms.CharField(
        label="موضوع درخواست",
        max_length=300,
        widget=forms.TextInput(attrs={
            "class": "form-control form-control-lg",
            "placeholder": "موضوع درخواست را بنویسید",
            "autocomplete": "off",
        }),
    )
    body_html = forms.CharField(
        label="متن درخواست",
        max_length=getattr(settings, "ONLINE_REQUEST_MAX_BODY_LENGTH", 50_000),
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 8, "dir": "rtl"}),
    )
    signature_data = forms.CharField(
        label="امضای وکیل",
        required=True,
        max_length=400_000,
        widget=forms.HiddenInput(attrs={"id": "online-request-signature-data"}),
        error_messages={"required": "امضای درخواست را در کادر مشخص‌شده ترسیم کنید."},
    )
    attachments = MultipleFileField(
        label="پیوست‌ها",
        required=False,
        widget=MultipleFileInput(attrs={
            "class": "form-control",
            "accept": ".pdf,.png,.jpg,.jpeg,.docx,.xlsx",
        }),
    )

    def clean_subject(self):
        value = self.cleaned_data["subject"].strip()
        if not value:
            raise forms.ValidationError("موضوع درخواست را وارد کنید.")
        return value

    def clean_body_html(self):
        value = sanitize_rich_html(self.cleaned_data["body_html"])
        if not rich_html_has_text(value):
            raise forms.ValidationError("متن درخواست را وارد کنید.")
        return value

    def clean_signature_data(self):
        value = (self.cleaned_data.get("signature_data") or "").strip()
        match = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/=\r\n]+)", value)
        if not match:
            raise forms.ValidationError("امضای ترسیم‌شده معتبر نیست؛ دوباره امضا کنید.")
        try:
            raw = base64.b64decode(match.group(1), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise forms.ValidationError("داده امضا قابل خواندن نیست.") from exc
        if len(raw) < 64 or len(raw) > 256 * 1024:
            raise forms.ValidationError("حجم امضا معتبر نیست؛ لطفاً دوباره امضا کنید.")
        if not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw) < 24 or raw[12:16] != b"IHDR":
            raise forms.ValidationError("فایل امضا باید یک تصویر PNG معتبر باشد.")
        width, height = struct.unpack(">II", raw[16:24])
        if not (200 <= width <= 2048 and 60 <= height <= 800):
            raise forms.ValidationError("ابعاد تصویر امضا معتبر نیست.")
        return raw

    def clean_attachments(self):
        files = self.cleaned_data.get("attachments", [])
        max_files = int(getattr(settings, "ONLINE_REQUEST_MAX_ATTACHMENTS", 5))
        # The signature is stored as a private OnlineRequestAttachment too, so it
        # consumes one slot in the existing service-level attachment limit.
        max_user_files = max(0, max_files - 1)
        max_size = int(getattr(settings, "ONLINE_REQUEST_MAX_ATTACHMENT_SIZE", 10 * 1024 * 1024))
        max_total = int(getattr(settings, "ONLINE_REQUEST_MAX_TOTAL_SIZE", 30 * 1024 * 1024))
        if len(files) > max_user_files:
            raise forms.ValidationError(
                f"حداکثر {max_user_files} فایل پیوست به‌علاوه امضای وکیل قابل ارسال است."
            )

        total_size = sum(int(uploaded.size or 0) for uploaded in files)
        if total_size > max_total:
            raise forms.ValidationError("حجم مجموع پیوست‌ها از ۳۰ مگابایت بیشتر است.")

        allowed = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".xlsx"}
        for uploaded in files:
            name = Path(str(uploaded.name).replace("\\", "/")).name[:255]
            if name == SIGNATURE_ATTACHMENT_NAME or name.startswith("__lawyer_signature__"):
                raise forms.ValidationError("نام این فایل برای امضای سیستمی رزرو شده است.")
            suffix = Path(name).suffix.lower()
            if suffix not in allowed:
                raise forms.ValidationError(f"نوع فایل «{name}» مجاز نیست.")
            if uploaded.size <= 0 or uploaded.size > max_size:
                raise forms.ValidationError(f"حجم فایل «{name}» باید بین ۱ بایت تا ۱۰ مگابایت باشد.")
            header = uploaded.read(16)
            uploaded.seek(0)
            if suffix == ".pdf" and not header.startswith(b"%PDF-"):
                raise forms.ValidationError(f"فایل «{name}» محتوای PDF معتبر ندارد.")
            if suffix == ".png" and not header.startswith(b"\x89PNG\r\n\x1a\n"):
                raise forms.ValidationError(f"فایل «{name}» تصویر PNG معتبر نیست.")
            if suffix in {".jpg", ".jpeg"} and not header.startswith(b"\xff\xd8\xff"):
                raise forms.ValidationError(f"فایل «{name}» تصویر JPEG معتبر نیست.")
            if suffix in {".docx", ".xlsx"}:
                if not header.startswith(b"PK\x03\x04"):
                    raise forms.ValidationError(f"فایل «{name}» بسته Office معتبر نیست.")
                try:
                    with ZipFile(uploaded) as archive:
                        names = set(archive.namelist())
                    expected = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
                    if "[Content_Types].xml" not in names or expected not in names:
                        raise forms.ValidationError(f"ساختار فایل «{name}» معتبر نیست.")
                except BadZipFile as exc:
                    raise forms.ValidationError(f"فایل «{name}» بسته Office معتبر نیست.") from exc
                finally:
                    uploaded.seek(0)
        return files


# ONLINE_REQUEST_TEMPLATE_ASSISTANT_PHASE2
class OnlineRequestSubmissionForm(OnlineRequestSubmissionForm):
    """Existing signed-request form extended with admin-managed dynamic templates."""

    form_data = forms.CharField(
        required=False,
        max_length=50_000,
        widget=forms.HiddenInput(attrs={"id": "id_form_data"}),
    )

    def __init__(self, *args, **kwargs):
        from apps.secretariat.models import OnlineRequestTemplate

        super().__init__(*args, **kwargs)
        self.templates = {
            item.code: item
            for item in OnlineRequestTemplate.objects.filter(is_active=True).order_by(
                "category", "sort_order", "title"
            )
        }
        legacy = list(OnlineRequest.RequestType.choices)
        legacy_codes = {value for value, _label in legacy}
        configured_codes = set(OnlineRequestTemplate.objects.values_list("code", flat=True))
        choices = [("", "نوع درخواست را انتخاب کنید")]
        for value, label in legacy:
            template = self.templates.get(value)
            if template is not None:
                choices.append((value, template.title))
            elif value not in configured_codes:
                # Preserve a legacy choice only when no template has ever been configured.
                choices.append((value, label))
        choices.extend(
            (code, template.title)
            for code, template in self.templates.items()
            if code not in legacy_codes
        )
        self.fields["request_type"].choices = choices

    def clean(self):
        cleaned = super().clean()
        request_type = cleaned.get("request_type")
        template = self.templates.get(request_type)
        raw_data = cleaned.get("form_data") or "{}"

        if template is None:
            if raw_data.strip() not in {"", "{}"}:
                self.add_error("form_data", "برای این نوع درخواست، پاسخ پویایی تعریف نشده است.")
            cleaned["request_template"] = None
            cleaned["template_answers"] = {}
            cleaned["template_snapshot"] = {}
            cleaned["template_version"] = 0
            return cleaned

        from .online_request_assistant import validate_template_answers
        try:
            answers = validate_template_answers(template, raw_data)
        except ValidationError as exc:
            self.add_error("form_data", exc)
            return cleaned

        cleaned["request_template"] = template
        cleaned["template_answers"] = answers
        cleaned["template_version"] = template.version
        cleaned["template_snapshot"] = {
            "_template_code": template.code,
            "_template_title": template.title,
            "_template_version": template.version,
            **answers,
        }
        return cleaned
