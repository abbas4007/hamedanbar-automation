
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.forms import inlineformset_factory, BaseInlineFormSet
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from apps.secretariat.jalali_forms import JalaliDateField
from apps.accounts.managers import MEMBERS_GROUP_NAME, MANAGERS_GROUP_NAME
from apps.members.models import MemberProfile, MemberEducation, MemberTransfer


def _require_profile_management_access(request):
    user = request.user

    if not user.is_active:
        raise PermissionDenied

    if user.is_superuser:
        return

    if user.groups.filter(name=MANAGERS_GROUP_NAME).exists():
        return

    raise PermissionDenied("شما مجوز مدیریت پرونده اعضا را ندارید.")


def _member_profiles_queryset():
    """
    فقط پرونده‌های حساب‌های گروه Members.
    حساب‌های کارمندی و مدیریتی حتی در صورت داشتن MemberProfile
    در این بخش نمایش داده نمی‌شوند.
    """

    return (
        MemberProfile.objects
        .filter(
            user__groups__name=MEMBERS_GROUP_NAME,
            user__is_staff=False,
            user__is_superuser=False,
        )
        .select_related("user")
        .distinct()
    )

class JalaliDateFormMixin:
    """Use the shared project Jalali date field for every DateField."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for name, original_field in list(self.fields.items()):
            if not isinstance(original_field, forms.DateField):
                continue

            self.fields[name] = JalaliDateField(
                required=original_field.required,
                label=original_field.label,
                initial=original_field.initial,
                help_text=original_field.help_text,
                validators=original_field.validators,
                disabled=original_field.disabled,
                localize=original_field.localize,
            )
class StaffMemberProfileForm(JalaliDateFormMixin,forms.ModelForm):
    class Meta:
        model = MemberProfile
        exclude = (
            "user",
            "profile_photo",
            "education_level",
            "education_field",
            "university_name",
            "graduation_year",
            "created_at",
            "updated_at",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = "form-check-input"
            elif isinstance(field.widget, (forms.Select, forms.SelectMultiple)):
                field.widget.attrs["class"] = "form-select"
            else:
                field.widget.attrs["class"] = "form-control"

            # if isinstance(field, forms.DateField):
            #     field.widget = forms.DateInput(
            #         attrs={
            #             "class": "form-control",
            #             "type": "date",
            #         },
            #         format="%Y-%m-%d",
            #     )
            #     field.input_formats = ["%Y-%m-%d"]


class StyledMemberInlineFormSet(BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for form in self.forms :
            for field in form.fields.values() :
                if isinstance(field.widget, forms.CheckboxInput) :
                    field.widget.attrs["class"] = "form-check-input"

                elif isinstance(field.widget, (forms.Select, forms.SelectMultiple)) :
                    field.widget.attrs["class"] = "form-select"

                else :
                    classes = field.widget.attrs.get("class", "").split()

                    if "form-control" not in classes :
                        classes.append("form-control")

                    field.widget.attrs["class"] = " ".join(classes)

class MemberEducationForm(JalaliDateFormMixin, forms.ModelForm):
    class Meta:
        model = MemberEducation
        fields = (
            "degree_group",
            "degree_level",
            "field_of_study",
            "university_name",
            "graduation_date",
            "graduation_year",
            "notes",
        )


class MemberTransferForm(JalaliDateFormMixin, forms.ModelForm):
    class Meta:
        model = MemberTransfer
        fields = (
            "source_bar",
            "source_province",
            "source_city",
            "destination_bar",
            "destination_province",
            "destination_city",
            "transfer_date",
            "decision_number",
            "decision_date",
            "notes",
        )
MemberEducationFormSet = inlineformset_factory(
    MemberProfile,
    MemberEducation,
    form=MemberEducationForm,
    fields=(
        "degree_group",
        "degree_level",
        "field_of_study",
        "university_name",
        "graduation_date",
        "graduation_year",
        "notes",
    ),
    formset=StyledMemberInlineFormSet,
    extra=1,
    can_delete=True,
    max_num=20,
    validate_max=True,
)


MemberTransferFormSet = inlineformset_factory(
    MemberProfile,
    MemberTransfer,
    form=MemberTransferForm,
    fields=(
        "source_bar",
        "source_province",
        "source_city",
        "destination_bar",
        "destination_province",
        "destination_city",
        "transfer_date",
        "decision_number",
        "decision_date",
        "notes",
    ),
    formset=StyledMemberInlineFormSet,
    extra=1,
    can_delete=False,
    max_num=30,
    validate_max=True,
)

@login_required(login_url="accounts:staff_login")
@require_http_methods(["GET"])
def staff_member_profile_list(request):
    _require_profile_management_access(request)

    queryset = _member_profiles_queryset()

    query = request.GET.get("q", "").strip()
    member_type = request.GET.get("member_type", "").strip()
    status = request.GET.get("status", "").strip()

    if query:
        queryset = queryset.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(national_code__icontains=query)
            | Q(license_number__icontains=query)
            | Q(user__mobile__icontains=query)
            | Q(father_name__icontains=query)
        )

    valid_member_types = dict(MemberProfile.MemberType.choices)
    if member_type in valid_member_types:
        queryset = queryset.filter(member_type=member_type)

    valid_statuses = dict(MemberProfile.MembershipStatus.choices)
    if status in valid_statuses:
        queryset = queryset.filter(membership_status=status)

    queryset = queryset.order_by("last_name", "first_name", "pk")

    paginator = Paginator(queryset, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "accounts/staff_member_profile_list.html",
        {
            "page_obj": page_obj,
            "query": query,
            "member_type": member_type,
            "status": status,
            "member_types": MemberProfile.MemberType.choices,
            "statuses": MemberProfile.MembershipStatus.choices,
            "total_count": paginator.count,
        },
    )


@login_required(login_url="accounts:staff_login")
@require_http_methods(["GET", "POST"])
def staff_member_profile_detail(request, pk):
    _require_profile_management_access(request)

    profile = get_object_or_404(
        _member_profiles_queryset(),
        pk=pk,
    )

    if request.method == "POST":
        profile_form = StaffMemberProfileForm(
            request.POST,
            instance=profile,
        )
        education_formset = MemberEducationFormSet(
            request.POST,
            instance=profile,
            prefix="education",
        )
        transfer_formset = MemberTransferFormSet(
            request.POST,
            instance=profile,
            prefix="transfer",
        )

        if (
            profile_form.is_valid()
            and education_formset.is_valid()
            and transfer_formset.is_valid()
        ):
            with transaction.atomic():
                profile_form.save()
                education_formset.save()
                transfer_formset.save()

            messages.success(request, "پرونده عضو با موفقیت ذخیره شد.")
            return redirect(
                "accounts:staff_member_profile_detail",
                pk=profile.pk,
            )

        messages.error(
            request,
            "بعضی از اطلاعات واردشده معتبر نیستند. موارد مشخص‌شده را بررسی کن.",
        )

    else:
        profile_form = StaffMemberProfileForm(instance=profile)
        education_formset = MemberEducationFormSet(
            instance=profile,
            prefix="education",
        )
        transfer_formset = MemberTransferFormSet(
            instance=profile,
            prefix="transfer",
        )

    return render(
        request,
        "accounts/staff_member_profile_detail.html",
        {
            "profile": profile,
            "profile_form": profile_form,
            "education_formset": education_formset,
            "transfer_formset": transfer_formset,
        },
    )
