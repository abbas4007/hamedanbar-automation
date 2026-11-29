from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .jalali_forms import JalaliDateField
from .models import Letter


class LetterRegistryFilterForm(forms.Form):
    q = forms.CharField(
        required=False,
        max_length=200,
        label="جست‌وجو",
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": "شماره ثبت، موضوع، فرستنده یا گیرنده",
        }),
    )
    status = forms.ChoiceField(
        required=False,
        label="وضعیت نامه",
        choices=(
            ("", "همه وضعیت‌ها"),
            (Letter.Status.REGISTERED, Letter.Status.REGISTERED.label),
            (Letter.Status.ARCHIVED, Letter.Status.ARCHIVED.label),
            (Letter.Status.CANCELED, Letter.Status.CANCELED.label),
        ),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    dispatch_status = forms.ChoiceField(
        required=False,
        label="وضعیت ارسال",
        choices=(
            ("", "همه وضعیت‌های ارسال"),
            ("pending", "در انتظار ارسال"),
            ("dispatched", "ارسال شده"),
        ),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    date_from = JalaliDateField(
        required=False,
        label="از تاریخ ثبت",
    )
    date_to = JalaliDateField(
        required=False,
        label="تا تاریخ ثبت",
    )

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("date_from")
        end = cleaned.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "تاریخ پایان نباید پیش از تاریخ شروع باشد.")
        return cleaned


class LetterDispatchForm(forms.Form):
    recipient_name = forms.CharField(
        required=False,
        max_length=250,
        label="نام شخص گیرنده",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    recipient_organization = forms.CharField(
        required=False,
        max_length=250,
        label="سازمان گیرنده",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    recipient_department = forms.CharField(
        required=False,
        max_length=250,
        label="واحد / بخش مخاطب",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    recipient_address = forms.CharField(
        required=False,
        label="نشانی گیرنده",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )
    dispatch_date = JalaliDateField(
        required=True,
        label="تاریخ ارسال",
        help_text="تاریخ واقعی تحویل نامه به روش ارسال را وارد کنید.",
    )
    dispatch_method = forms.ChoiceField(
        required=True,
        label="روش ارسال",
        choices=Letter.DispatchMethod.choices,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    dispatch_tracking_number = forms.CharField(
        required=False,
        max_length=100,
        label="شماره پیگیری / بارنامه",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    def __init__(self, *args, letter: Letter, **kwargs):
        self.letter = letter
        initial = dict(kwargs.pop("initial", {}) or {})
        for field in (
            "recipient_name",
            "recipient_organization",
            "recipient_department",
            "recipient_address",
        ):
            initial.setdefault(field, getattr(letter, field, ""))
        kwargs["initial"] = initial
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        name = (cleaned.get("recipient_name") or "").strip()
        organization = (cleaned.get("recipient_organization") or "").strip()
        if not name and not organization:
            self.add_error(
                "recipient_organization",
                "برای نامه صادره، نام شخص یا سازمان گیرنده الزامی است.",
            )

        dispatch_date = cleaned.get("dispatch_date")
        if dispatch_date and dispatch_date > timezone.localdate():
            self.add_error("dispatch_date", "تاریخ ارسال نمی‌تواند در آینده باشد.")
        registered_at = self.letter.registered_at
        if registered_at is not None:
            registered_date = (
                timezone.localtime(registered_at).date()
                if timezone.is_aware(registered_at)
                else registered_at.date()
            )
        else:
            registered_date = None
        if dispatch_date and registered_date and dispatch_date < registered_date:
            self.add_error(
                "dispatch_date",
                "تاریخ ارسال نمی‌تواند پیش از تاریخ ثبت دبیرخانه باشد.",
            )
        return cleaned
