from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.urls import reverse

from apps.organizations.appointment_admin_forms import (
    OrganizationalAppointmentAdminForm,
    OrganizationalPositionAdminForm,
)
from apps.organizations.employee_admin import EmployeeManagementForm
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import (
    Association,
    OrganizationalUnit,
    StaffMembership,
    UnitAssignment,
)
from apps.organizations.staff_unit_policy import staff_assignable_unit_queryset

# HMB_STAFF_UNIT_SCOPE_V1
from apps.secretariat.jalali_forms import JalaliDateField
from apps.secretariat.online_request_models import OnlineRequestReceptionSetting

User = get_user_model()


class StyledFormMixin:
    """Apply the same Bootstrap RTL controls used by the staff Accounts panel."""

    def style_fields(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(widget, forms.CheckboxSelectMultiple):
                # The widget is a group; Bootstrap's single-checkbox class belongs
                # on each input, not on the group container.
                widget.attrs.pop("class", None)
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault("class", "form-select")
            else:
                existing = widget.attrs.get("class", "").split()
                if "form-control" not in existing:
                    existing.append("form-control")
                widget.attrs["class"] = " ".join(existing)


class JalaliFormMixin:
    """Replace regular date fields with the project's shared Jalali field."""

    def replace_date_fields(self):
        for name, field in list(self.fields.items()):
            if not isinstance(field, forms.DateField) or isinstance(field, JalaliDateField):
                continue
            self.fields[name] = JalaliDateField(
                required=field.required,
                label=field.label,
                initial=field.initial,
                help_text=field.help_text,
                validators=field.validators,
                disabled=field.disabled,
            )


class StaffBaseForm(StyledFormMixin, JalaliFormMixin):
    def finish_init(self):
        self.replace_date_fields()
        self.style_fields()


class AssociationManagementForm(StaffBaseForm, forms.ModelForm):
    class Meta:
        model = Association
        fields = ("name", "code", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["code"].disabled = True
            self.fields["code"].help_text = "کد کانون پس از ایجاد ثابت است تا ارجاعات و تنظیمات سیستمی حفظ شوند."
        self.finish_init()


class OrganizationalUnitManagementForm(StaffBaseForm, forms.ModelForm):
    class Meta:
        model = OrganizationalUnit
        fields = ("association", "name", "code", "unit_type", "parent", "is_routable")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        associations = Association.objects.filter(is_active=True)
        if self.instance and self.instance.pk:
            associations = Association.objects.filter(pk=self.instance.association_id)
        else:
            associations = associations.exclude(online_request_reception_setting__isnull=False)
        self.fields["association"].queryset = associations.order_by("name")
        association_id = None
        if self.is_bound:
            association_id = self.data.get(self.add_prefix("association"))
        if not association_id and self.instance.pk:
            association_id = self.instance.association_id
        parents = OrganizationalUnit.objects.filter(is_active=True).select_related("association")
        if association_id:
            parents = parents.filter(association_id=association_id)
        else:
            parents = parents.none()
        if self.instance.pk:
            parents = parents.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = parents.order_by("name")
        self.finish_init()

    def clean(self):
        cleaned = super().clean()
        association = cleaned.get("association")
        parent = cleaned.get("parent")
        if association and parent and parent.association_id != association.pk:
            self.add_error("parent", "واحد بالادستی باید متعلق به همین کانون باشد.")
        return cleaned


class EmployeeOnboardingForm(StaffBaseForm, EmployeeManagementForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.finish_init()


class StaffMembershipManagementForm(StaffBaseForm, forms.ModelForm):
    class Meta:
        model = StaffMembership
        fields = ("employee_number", "joined_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            has_assignments = self.instance.assignments.exists()
            has_appointments = self.instance.organizational_appointments.exists()
            has_leadership = self.instance.leadership_assignments.exists()
            if has_assignments or has_appointments or has_leadership:
                self.fields["joined_at"].disabled = True
                self.fields["joined_at"].help_text = "به دلیل وجود سوابق انتساب یا مسئولیت، تاریخ شروع همکاری در این پنل قابل تغییر نیست."
        self.finish_init()


class UnitAssignmentTitleForm(StaffBaseForm, forms.Form):
    title = forms.CharField(label="عنوان شغلی / مسئولیت", max_length=150, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.finish_init()


class UnitAssignmentManagementForm(StaffBaseForm, forms.Form):
    # HMB_EMPLOYEE_ONBOARDING_SIMPLIFICATION_V1
    membership = forms.ModelChoiceField(label="کارمند", queryset=StaffMembership.objects.none())
    unit = forms.ModelChoiceField(label="واحد سازمانی", queryset=OrganizationalUnit.objects.none())
    title = forms.CharField(label="عنوان شغلی / مسئولیت", max_length=150, required=False)
    role = forms.ChoiceField(label="نقش در واحد", choices=UnitAssignment.Role.choices, initial=UnitAssignment.Role.STAFF)
    is_primary = forms.BooleanField(label="واحد اصلی کارمند باشد", required=False, initial=False)
    started_at = JalaliDateField(label="تاریخ شروع انتساب", initial=timezone.localdate)

    def __init__(self, *args, membership=None, **kwargs):
        super().__init__(*args, **kwargs)
        active_memberships = StaffMembership.objects.filter(
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            user__is_active=True,
            association__is_active=True,
        ).select_related("user", "association")
        self.fields["membership"].queryset = active_memberships
        unit_queryset = OrganizationalUnit.objects.filter(
            is_active=True,
            association__is_active=True,
        ).select_related("association")
        if membership is not None:
            # From an employee detail page, the target employee is fixed and every
            # new assignment is secondary. Primary-unit changes use the transfer flow.
            self.fields["membership"].queryset = active_memberships.filter(pk=membership.pk)
            self.fields["membership"].initial = membership.pk
            self.fields["membership"].disabled = True
            unit_queryset = unit_queryset.filter(association_id=membership.association_id)
            self.fields.pop("is_primary", None)
        self.fields["unit"].queryset = staff_assignable_unit_queryset(unit_queryset)
        self.finish_init()

    def clean(self):
        cleaned = super().clean()
        membership = cleaned.get("membership")
        unit = cleaned.get("unit")
        if membership and unit and membership.association_id != unit.association_id:
            self.add_error("unit", "واحد انتخاب‌شده متعلق به کانون محل عضویت کارمند نیست.")
        return cleaned


class PrimaryAssignmentTransferForm(StaffBaseForm, forms.Form):
    unit = forms.ModelChoiceField(label="واحد اصلی جدید", queryset=OrganizationalUnit.objects.none())
    title = forms.CharField(label="عنوان شغلی", max_length=150, required=False)
    effective_date = JalaliDateField(label="تاریخ اجرای انتقال", initial=timezone.localdate)

    def __init__(self, *args, membership=None, **kwargs):
        super().__init__(*args, **kwargs)
        units = OrganizationalUnit.objects.filter(is_active=True, association__is_active=True)
        if membership:
            units = units.filter(association_id=membership.association_id)
        else:
            units = units.none()
        self.fields["unit"].queryset = staff_assignable_unit_queryset(units).order_by("name")
        self.finish_init()


class ActionDateForm(StaffBaseForm, forms.Form):
    effective_date = JalaliDateField(label="تاریخ اجرا", required=False, initial=timezone.localdate)

    def __init__(self, *args, label=None, **kwargs):
        super().__init__(*args, **kwargs)
        if label:
            self.fields["effective_date"].label = label
        self.finish_init()


class OrganizationalPositionManagementForm(StaffBaseForm, OrganizationalPositionAdminForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            # HMB_POSITION_INTERNAL_CODE_V1: code is not an operator-editable field.
            for name in ("association", "scope", "unit_type"):
                if name in self.fields:
                    self.fields[name].disabled = True
        self.finish_init()


class OrganizationalAppointmentManagementForm(StaffBaseForm, OrganizationalAppointmentAdminForm):
    # HMB_ORG_MEMBER_APPOINTMENT_MULTISELECT_V5
    member_search_enabled = True
    member_search_url = ""

    class Media:
        js = ("accounts/js/organizational_member_search.js",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        single_field = self.fields["member_association_membership"]
        single_field.widget = forms.HiddenInput(attrs={"data-member-search-value": "true"})
        self.member_search_url = reverse("accounts:staff_org_member_search")

        association_id = None
        if self.is_bound:
            association_id = self.data.get(self.add_prefix("association"))
        else:
            association_value = self.initial.get("association")
            association_id = getattr(association_value, "pk", association_value)

        memberships = single_field.queryset
        if association_id:
            try:
                memberships = memberships.filter(association_id=int(association_id))
            except (TypeError, ValueError):
                memberships = memberships.none()
        single_field.queryset = memberships

        multi_field = forms.ModelMultipleChoiceField(
            queryset=memberships,
            required=True,
            label="وکلاء یا کارآموزان انتخاب‌شده",
            widget=forms.MultipleHiddenInput(attrs={"data-member-search-multiple-value": "true"}),
            error_messages={"required": "حداقل یک وکیل یا کارآموز انتخاب کنید."},
        )
        self.fields["member_association_memberships"] = multi_field

        if self.is_bound:
            multi_name = self.add_prefix("member_association_memberships")
            if hasattr(self.data, "getlist"):
                raw_ids = self.data.getlist(multi_name)
            else:
                raw_value = self.data.get(multi_name, [])
                raw_ids = raw_value if isinstance(raw_value, (list, tuple)) else ([raw_value] if raw_value else [])
            if not raw_ids:
                raw_single = self.data.get(self.add_prefix("member_association_membership"))
                raw_ids = [raw_single] if raw_single else []
        else:
            initial_ids = self.initial.get("member_association_memberships")
            if initial_ids is None:
                initial_ids = self.initial.get("member_association_membership")
            if hasattr(initial_ids, "all"):
                initial_ids = list(initial_ids.values_list("pk", flat=True))
            elif not isinstance(initial_ids, (list, tuple, set)):
                initial_ids = [getattr(initial_ids, "pk", initial_ids)] if initial_ids else []
            raw_ids = [str(value) for value in initial_ids if value]
            if not raw_ids:
                raw_single = self.initial.get("member_association_membership")
                raw_single = getattr(raw_single, "pk", raw_single)
                raw_ids = [str(raw_single)] if raw_single else []

        self.fields["member_association_memberships"].initial = raw_ids
        selected_by_id = {
            str(item.pk): item
            for item in memberships.select_related("member_profile", "member_profile__user").filter(pk__in=raw_ids)
        }
        self.member_search_selected_members = []
        for raw_id in raw_ids:
            item = selected_by_id.get(str(raw_id))
            if not item:
                continue
            profile = item.member_profile
            display_name = f"{profile.first_name or ''} {profile.last_name or ''}".strip()
            if not display_name:
                display_name = profile.user.get_full_name().strip() or profile.user.get_username()
            details = [profile.get_member_type_display()]
            if profile.license_number:
                details.append(f"شماره پرونده/پروانه {profile.license_number}")
            display = " — ".join([display_name, " | ".join(details)])
            self.member_search_selected_members.append({
                "id": item.pk,
                "display": display,
                "member_type": profile.member_type,
            })

        if self.member_search_selected_members:
            first = self.member_search_selected_members[0]
            single_field.initial = first["id"]
            single_field.widget.attrs["data-member-type"] = first["member_type"]
        self.finish_init()

    def clean(self):
        cleaned = super().clean()
        selected_members = cleaned.get("member_association_memberships")
        selected_single = cleaned.get("member_association_membership")
        if selected_members is not None:
            selected_ids = {item.pk for item in selected_members}
            if not selected_ids:
                self.add_error("member_association_memberships", "حداقل یک عضو انتخاب کنید.")
            elif len(selected_ids) > 50:
                self.add_error("member_association_memberships", "در هر نوبت حداکثر ۵۰ نفر را می‌توانید انتخاب کنید.")
            elif selected_single is None or selected_single.pk not in selected_ids:
                self.add_error(None, "فهرست اعضای انتخاب‌شده معتبر نیست؛ دوباره اعضا را انتخاب کنید.")
            else:
                position = cleaned.get("position")
                association = cleaned.get("association")
                if position and not position.allow_members:
                    self.add_error("position", "این سمت برای وکیل یا کارآموز مجاز نیست.")
                if position:
                    allowed_types = set(position.eligible_member_types or [])
                    incompatible = [
                        item for item in selected_members
                        if allowed_types and item.member_profile.member_type not in allowed_types
                    ]
                    if incompatible:
                        self.add_error(
                            "member_association_memberships",
                            "سمت انتخاب‌شده برای همه اعضای انتخاب‌شده مجاز نیست؛ نوع عضویت افراد را بررسی کنید.",
                        )
                if association and any(item.association_id != association.pk for item in selected_members):
                    self.add_error(
                        "member_association_memberships",
                        "همه اعضای انتخاب‌شده باید به کانون انتخاب‌شده تعلق داشته باشند.",
                    )
                if any(not item.is_eligible_for_appointment for item in selected_members):
                    self.add_error(
                        "member_association_memberships",
                        "یکی از عضویت‌های انتخاب‌شده فعال یا واجد شرایط انتصاب نیست.",
                    )
        return cleaned


class AssociationLeadershipManagementForm(StaffBaseForm, forms.Form):
    """Register the employee internal manager; presidency is a member appointment. HMB_ASSOCIATION_LEADERSHIP_SEPARATION_V1"""

    association = forms.ModelChoiceField(label="کانون", queryset=Association.objects.none())
    membership = forms.ModelChoiceField(label="کارمند کانون", queryset=StaffMembership.objects.none())
    started_at = JalaliDateField(label="تاریخ شروع مسئولیت", initial=timezone.localdate)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["association"].queryset = Association.objects.filter(is_active=True).order_by("name")
        self.fields["membership"].queryset = StaffMembership.objects.filter(
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            user__is_active=True,
            association__is_active=True,
        ).select_related("user", "association").order_by("user__last_name", "user__first_name")
        self.finish_init()

    def clean(self):
        cleaned = super().clean()
        association = cleaned.get("association")
        membership = cleaned.get("membership")
        if association and membership and association.pk != membership.association_id:
            self.add_error("membership", "کارمند به کانون انتخاب‌شده تعلق ندارد.")
        return cleaned


class OnlineRequestReceptionSettingForm(StaffBaseForm, forms.ModelForm):
    class Meta:
        model = OnlineRequestReceptionSetting
        fields = ("association", "receptionist")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["association"].queryset = Association.objects.filter(is_active=True).order_by("name")
        association_id = None
        if self.is_bound:
            association_id = self.data.get(self.add_prefix("association"))
        if not association_id and self.instance.pk:
            association_id = self.instance.association_id
        candidates = User.objects.filter(
            is_active=True,
            groups__name__in=("Employees", "Managers"),
        ).distinct()
        if association_id:
            from apps.organizations.models import UnitAssignment
            candidates = candidates.filter(
                staff_memberships__association_id=association_id,
                staff_memberships__status=StaffMembership.Status.ACTIVE,
                staff_memberships__ended_at__isnull=True,
                staff_memberships__assignments__unit__code__iexact="secretariat",
                staff_memberships__assignments__is_active=True,
                staff_memberships__assignments__ended_at__isnull=True,
                staff_memberships__assignments__unit__is_active=True,
            )
        else:
            candidates = candidates.none()
        self.fields["receptionist"].queryset = candidates.order_by("last_name", "first_name", "username")
        self.finish_init()

    def clean(self):
        cleaned = super().clean()
        association = cleaned.get("association")
        receptionist = cleaned.get("receptionist")
        if association and receptionist:
            from apps.secretariat.access import active_online_request_reception_assignments
            if not active_online_request_reception_assignments(
                receptionist, association_id=association.pk
            ).exists():
                self.add_error("receptionist", "کارمند باید انتساب فعال در دبیرخانه همین کانون داشته باشد.")
        return cleaned
