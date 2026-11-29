from django import forms
from django.core.exceptions import ValidationError

from apps.members.models import ProfilePhotoEditWindow

from .jalali_datetime_utils import format_jalali_datetime, parse_jalali_datetime


class ProfilePhotoEditWindowForm(forms.ModelForm):
    starts_at = forms.CharField(
        label="شروع بازه (تاریخ و ساعت شمسی)",
        widget=forms.TextInput(attrs={
            "class": "form-control jalali-date-time-input",
            "data-jdp": "",
            "autocomplete": "off",
            "placeholder": "۱۴۰۵/۰۹/۰۲ ۰۸:۳۰",
            "inputmode": "numeric",
        }),
        help_text="تاریخ و ساعت را به شمسی انتخاب کنید.",
    )
    ends_at = forms.CharField(
        label="پایان بازه (تاریخ و ساعت شمسی)",
        widget=forms.TextInput(attrs={
            "class": "form-control jalali-date-time-input",
            "data-jdp": "",
            "autocomplete": "off",
            "placeholder": "۱۴۰۵/۰۹/۰۵ ۱۷:۰۰",
            "inputmode": "numeric",
        }),
        help_text="پایان بازه باید بعد از شروع آن باشد.",
    )

    class Meta:
        model = ProfilePhotoEditWindow
        fields = ("title", "starts_at", "ends_at", "is_active")
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control", "maxlength": 120}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
        labels = {
            "title": "عنوان بازه",
            "is_active": "این بازه فعال باشد",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and not self.is_bound:
            self.initial["starts_at"] = format_jalali_datetime(self.instance.starts_at)
            self.initial["ends_at"] = format_jalali_datetime(self.instance.ends_at)

    def clean_starts_at(self):
        return parse_jalali_datetime(self.cleaned_data["starts_at"])

    def clean_ends_at(self):
        return parse_jalali_datetime(self.cleaned_data["ends_at"])

    def clean(self):
        cleaned = super().clean()
        starts_at = cleaned.get("starts_at")
        ends_at = cleaned.get("ends_at")
        if starts_at and ends_at and ends_at <= starts_at:
            self.add_error("ends_at", ValidationError("پایان بازه باید بعد از زمان شروع باشد."))
        return cleaned
