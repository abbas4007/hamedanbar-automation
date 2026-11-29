from django import forms

from apps.members.models import MemberProfile


class MemberProfileChoiceField(forms.ModelChoiceField):
    """Show a useful recipient label without exposing national identifiers."""

    def label_from_instance(self, obj):
        user = obj.user

        name = (
                   f"{(obj.first_name or '').strip()} "
                   f"{(obj.last_name or '').strip()}"
               ).strip() or user.get_username()

        parts = [name]
        official_number = obj.license_number
        if official_number:
            parts.append(f"پرونده/پروانه: {official_number}")
        mobile = getattr(user, "mobile", "")
        if mobile:
            parts.append(f"موبایل: {mobile}")
        return " — ".join(parts)


class SendToMemberForm(forms.Form):
    member_profile = MemberProfileChoiceField(
        queryset=MemberProfile.objects.none(),
        label="وکیل یا کارآموز گیرنده",
        empty_label="انتخاب عضو",
        widget=forms.HiddenInput(attrs={"id": "id_member_profile"}),
    )
    internal_note = forms.CharField(
        required=False,
        label="یادداشت داخلی دبیرخانه (برای گیرنده نمایش داده نمی‌شود)",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
        max_length=4000,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member_profile"].queryset = (
            MemberProfile.objects.filter(user__is_active=True)
            .select_related("user")
            .order_by("last_name", "first_name", "user__username")
        )
