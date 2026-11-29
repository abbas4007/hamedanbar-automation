from django import forms

from .normalization import (
    clean_registration_number_display,
    normalize_registration_number,
)


class OnlineRequestRegistrationForm(forms.Form):
    registration_number = forms.CharField(
        label="شماره ثبت دبیرخانه",
        max_length=50,
        widget=forms.TextInput(attrs={"class": "form-control", "dir": "ltr"}),
    )

    def clean_registration_number(self):
        value = clean_registration_number_display(self.cleaned_data["registration_number"])
        if not normalize_registration_number(value):
            raise forms.ValidationError("شماره ثبت دبیرخانه الزامی است.")
        return value


class OnlineRequestRejectionForm(forms.Form):
    reason = forms.CharField(
        label="علت رد درخواست",
        min_length=5,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}),
    )

    def clean_reason(self):
        return self.cleaned_data["reason"].strip()
