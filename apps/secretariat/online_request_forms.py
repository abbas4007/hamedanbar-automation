from django import forms

from apps.organizations.models import OrganizationalUnit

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


class OnlineRequestRouteForm(forms.Form):
    recipient_unit = forms.ModelChoiceField(
        label="واحد مقصد",
        queryset=OrganizationalUnit.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
        empty_label="انتخاب واحد مقصد",
    )
    internal_note = forms.CharField(
        label="توضیح ارجاع (اختیاری)",
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )

    def __init__(self, *args, association_id, current_unit_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        units = OrganizationalUnit.objects.filter(
            association_id=association_id,
            association__is_active=True,
            is_active=True,
            is_routable=True,
        ).order_by("name")
        if current_unit_id:
            units = units.exclude(pk=current_unit_id)
        else:
            units = units.exclude(code__iexact="secretariat")
        self.fields["recipient_unit"].queryset = units

    def clean_internal_note(self):
        return (self.cleaned_data.get("internal_note") or "").strip()
