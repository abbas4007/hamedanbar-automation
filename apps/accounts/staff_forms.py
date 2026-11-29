from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
from .utils import normalize_mobile

User = get_user_model()


class StaffAccountForm(forms.ModelForm):
    """Create/update staff accounts without exposing Django admin flags."""

    ROLE_EMPLOYEE = EMPLOYEES_GROUP_NAME
    ROLE_MANAGER = MANAGERS_GROUP_NAME

    role = forms.ChoiceField(
        label="نقش سازمانی",
        choices=((ROLE_EMPLOYEE, "کارمند"), (ROLE_MANAGER, "مدیر")),
        initial=ROLE_EMPLOYEE,
    )
    password1 = forms.CharField(
        label="رمز عبور",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
        help_text="برای ویرایش، در صورت خالی گذاشتن این فیلد رمز قبلی حفظ می‌شود.",
    )
    password2 = forms.CharField(
        label="تکرار رمز عبور",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "mobile", "email")
        labels = {
            "username": "نام کاربری",
            "first_name": "نام",
            "last_name": "نام خانوادگی",
            "mobile": "شماره موبایل",
            "email": "پست الکترونیک",
        }
        widgets = {
            "username": forms.TextInput(attrs={"class": "form-control", "autocomplete": "username"}),
            "first_name": forms.TextInput(attrs={"class": "form-control", "autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"class": "form-control", "autocomplete": "family-name"}),
            "mobile": forms.TextInput(attrs={"class": "form-control", "inputmode": "tel", "dir": "ltr"}),
            "email": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
        }

    def __init__(self, *args, actor, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        self.fields["role"].widget.attrs.update({"class": "form-select"})

        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        self.fields["mobile"].required = False
        self.fields["email"].required = False

        # Managers can create/manage Employees only. Only superusers may
        # grant the Managers role, preventing privilege escalation.
        if not actor.is_superuser:
            self.fields["role"].choices = ((self.ROLE_EMPLOYEE, "کارمند"),)

        if self.instance and self.instance.pk:
            if self.instance.groups.filter(name=MANAGERS_GROUP_NAME).exists():
                self.initial.setdefault("role", self.ROLE_MANAGER)
            else:
                self.initial.setdefault("role", self.ROLE_EMPLOYEE)
        else:
            self.initial.setdefault("role", self.ROLE_EMPLOYEE)

    def clean_mobile(self):
        value = self.cleaned_data.get("mobile")
        try:
            return normalize_mobile(value)
        except ValidationError as exc:
            raise forms.ValidationError(exc.messages) from exc

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1") or ""
        password2 = cleaned_data.get("password2") or ""
        is_create = not bool(self.instance and self.instance.pk)

        if is_create and not password1:
            self.add_error("password1", "برای حساب جدید تعیین رمز عبور الزامی است.")
        if password1 or password2:
            if password1 != password2:
                self.add_error("password2", "تکرار رمز عبور با رمز واردشده یکسان نیست.")
            elif password1:
                try:
                    validate_password(password1, self.instance)
                except ValidationError as exc:
                    self.add_error("password1", exc)

        role = cleaned_data.get("role")
        if not self.actor.is_superuser and role != self.ROLE_EMPLOYEE:
            self.add_error("role", "فقط ابرمدیر اجازه تعیین نقش مدیر را دارد.")

        return cleaned_data
