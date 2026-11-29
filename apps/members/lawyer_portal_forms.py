from __future__ import annotations

from pathlib import Path

from django import forms

from .models import MemberProfile


class LawyerProfileForm(forms.ModelForm):
    email = forms.EmailField(
        label="ایمیل",
        required=False,
        widget=forms.EmailInput(attrs={"class": "form-control", "dir": "ltr", "autocomplete": "email"}),
    )

    class Meta:
        model = MemberProfile
        fields = (
            "office_phone",
            "office_address",
            "postal_code",
            "education_level",
            "education_field",
            "university_name",
            "graduation_year",
            "practice_areas",
            "profile_photo",
        )
        widgets = {
            "office_phone": forms.TextInput(attrs={"class": "form-control", "dir": "ltr", "placeholder": "مثلاً ۰۸۱۳xxxxxxx"}),
            "office_address": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "postal_code": forms.TextInput(attrs={"class": "form-control", "dir": "ltr", "inputmode": "numeric", "maxlength": "10"}),
            "education_level": forms.Select(attrs={"class": "form-select"}),
            "education_field": forms.TextInput(attrs={"class": "form-control", "placeholder": "مثلاً حقوق خصوصی"}),
            "university_name": forms.TextInput(attrs={"class": "form-control"}),
            "graduation_year": forms.NumberInput(attrs={"class": "form-control", "min": "1300", "max": "1500", "inputmode": "numeric"}),
            "practice_areas": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "حوزه‌های تخصصی یا زمینه‌های فعالیت"}),
            "profile_photo": forms.FileInput(attrs={"class": "form-control", "accept": ".jpg,.jpeg,.png,.webp"}),
        }

    def __init__(self, *args, allow_profile_photo=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.allow_profile_photo = bool(allow_profile_photo)
        if not self.allow_profile_photo:
            # Fail closed: even a crafted POST with a file cannot update the
            # model field while the administrator has not opened a window.
            self.fields.pop("profile_photo", None)
        self.fields["email"].initial = getattr(self.instance.user, "email", "") if self.instance and self.instance.pk else ""
        for field in self.fields.values():
            field.required = False

    def clean_postal_code(self):
        value = (self.cleaned_data.get("postal_code") or "").strip()
        value = value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        if value and (not value.isdigit() or len(value) != 10):
            raise forms.ValidationError("کد پستی باید ۱۰ رقم باشد.")
        return value

    def clean_graduation_year(self):
        value = self.cleaned_data.get("graduation_year")
        if value is not None and not 1300 <= value <= 1500:
            raise forms.ValidationError("سال فراغت از تحصیل معتبر نیست.")
        return value

    def clean_profile_photo(self):
        uploaded = self.cleaned_data.get("profile_photo")
        if not uploaded:
            return uploaded
        if uploaded.size > 2 * 1024 * 1024:
            raise forms.ValidationError("حجم تصویر پروفایل نباید بیشتر از ۲ مگابایت باشد.")

        filename = Path(uploaded.name.replace("\\", "/")).name
        suffix = Path(filename).suffix.lower()
        header = uploaded.read(16)
        uploaded.seek(0)
        valid = (
            (suffix in {".jpg", ".jpeg"} and header.startswith(b"\xff\xd8\xff"))
            or (suffix == ".png" and header.startswith(b"\x89PNG\r\n\x1a\n"))
            or (suffix == ".webp" and header.startswith(b"RIFF") and header[8:12] == b"WEBP")
        )
        if not valid:
            raise forms.ValidationError("فقط تصویر معتبر PNG، JPG یا WebP قابل بارگذاری است.")
        return uploaded

    def save(self, commit=True):
        profile = super().save(commit=False)
        if commit:
            profile.save()
            self.save_m2m()
            user = profile.user
            user.email = self.cleaned_data.get("email", "")
            user.save(update_fields=["email"])
        return profile
