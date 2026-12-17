from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from .models import Association, OrganizationalUnit, StaffMembership


MEMBER_TYPE_CHOICES = (
    ("lawyer", "وکیل"),
    ("trainee", "کارآموز"),
)


class OrganizationalPositionAdminForm(forms.ModelForm):
    """Friendly admin form for the catalog of formal appointments."""

    eligible_member_types = forms.MultipleChoiceField(
        label="انواع عضو مجاز",
        choices=MEMBER_TYPE_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "فقط برای انتصاب وکیل/کارآموز کاربرد دارد. خالی بودن یعنی هر دو نوع عضو مجازند."
        ),
    )

    class Meta:
        model = OrganizationalPosition
        # HMB_POSITION_INTERNAL_CODE_V1: the technical code is deliberately omitted.
        fields = (
            "association",
            "title",
            "scope",
            "unit_type",
            "max_active_holders",
            "eligible_member_types",
            "is_active",
        )

    class Media:
        js = ("organizations/js/organizational_position_admin.js",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: all newly defined positions are member-only.
        if not self.instance.pk:
            self.instance.allow_members = True
            self.instance.allow_staff = False
        self.fields["eligible_member_types"].help_text = "در صورت خالی بودن، وکیل و کارآموز هر دو مجاز هستند."

        if "scope" in self.fields:
            self.fields["scope"].label = "محل انتصاب"
            self.fields["scope"].help_text = (
                "«کل کانون» یعنی بدون انتخاب واحد؛ «واحد سازمانی» یعنی انتصاب در یک واحد مشخص."
            )
        if "unit_type" in self.fields:
            self.fields["unit_type"].label = "محدودیت نوع واحد"
            self.fields["unit_type"].help_text = (
                "فقط برای سمت‌های واحدمحور؛ مثلاً رئیس کمیسیون فقط در واحدی از نوع کمیسیون."
            )
        if "max_active_holders" in self.fields:
            self.fields["max_active_holders"].help_text = (
                "حداکثر تعداد دارندگان هم‌زمان در همان محدوده؛ خالی یعنی بدون محدودیت."
            )
        if "is_active" in self.fields:
            self.fields["is_active"].help_text = (
                "سمت غیرفعال برای انتصاب جدید نمایش داده نمی‌شود؛ سوابق قبلی حفظ می‌شوند."
            )

    def clean(self):
        cleaned_data = super().clean()
        max_holders = cleaned_data.get("max_active_holders")

        if self.instance.pk and max_holders is not None:
            appointments = OrganizationalAppointment.objects.filter(
                position_id=self.instance.pk,
                ended_at__isnull=True,
                started_at__lte=timezone.localdate(),
            )

            scope = cleaned_data.get("scope") or self.instance.scope
            if scope == OrganizationalPosition.Scope.ASSOCIATION:
                current_count = appointments.filter(unit__isnull=True).count()
                if current_count > max_holders:
                    raise ValidationError(
                        "ظرفیت جدید کمتر از تعداد دارندگان فعلی این سمت است."
                    )
            else:
                counts = {}
                for unit_id in appointments.values_list("unit_id", flat=True):
                    counts[unit_id] = counts.get(unit_id, 0) + 1
                if any(count > max_holders for count in counts.values()):
                    raise ValidationError(
                        "ظرفیت جدید کمتر از تعداد دارندگان فعلی یکی از واحدهاست."
                    )

        return cleaned_data


class PositionEligibilitySelect(forms.Select):
    """Expose eligibility metadata so the admin form can filter options live."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        position = getattr(value, "instance", None)
        if position is not None:
            option["attrs"].update({
                "data-association": str(position.association_id),
                "data-allow-members": "1" if position.allow_members else "0",
                "data-allow-staff": "1" if position.allow_staff else "0",
                "data-scope": position.scope,
                "data-unit-type": position.unit_type or "",
                "data-member-types": ",".join(position.eligible_member_types or []),
            })
        return option


class OrganizationalUnitSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        unit = getattr(value, "instance", None)
        if unit is not None:
            option["attrs"]["data-association"] = str(unit.association_id)
            option["attrs"]["data-unit-type"] = unit.unit_type
        return option


class MemberAssociationMembershipSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        membership = getattr(value, "instance", None)
        if membership is not None:
            option["attrs"]["data-member-type"] = membership.member_profile.member_type
            option["attrs"]["data-association"] = str(membership.association_id)
        return option


# HMB_ORG_MEMBER_APPOINTMENT_SEARCH_V1
class OrganizationalAppointmentAdminForm(forms.ModelForm):
    '''Admin form for appointing lawyers/trainees to professional positions only.'''

    class Meta:
        model = OrganizationalAppointment
        fields = (
            "association",
            "position",
            "unit",
            "member_association_membership",
            "started_at",
            "notes",
        )
        widgets = {
            "position": PositionEligibilitySelect,
            "unit": OrganizationalUnitSelect,
            "member_association_membership": MemberAssociationMembershipSelect,
        }

    class Media:
        js = ("organizations/js/organizational_appointment_admin.js",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        if "association" not in self.fields or "position" not in self.fields:
            return

        active_associations = Association.objects.filter(is_active=True).order_by("name")
        self.fields["association"].queryset = active_associations
        self.fields["association"].label = "کانون"

        association_id = self._association_id(active_associations)
        if association_id and not self.is_bound and not self.instance.pk:
            self.initial.setdefault("association", association_id)

        positions = OrganizationalPosition.objects.filter(
            is_active=True,
            association__is_active=True,
            allow_members=True,
        ).select_related("association").order_by("title")
        units = OrganizationalUnit.objects.filter(
            is_active=True,
            association__is_active=True,
        ).select_related("association", "parent").order_by("name")

        if association_id:
            positions = positions.filter(association_id=association_id)
            units = units.filter(association_id=association_id)

        self.fields["position"].queryset = positions
        self.fields["position"].label = "سمت تشکیلاتی"
        self.fields["position"].help_text = "فقط سمت‌های تشکیلاتی ویژه وکلا و کارآموزان."
        self.fields["unit"].queryset = units
        self.fields["unit"].label = "واحد مربوطه"
        self.fields["unit"].help_text = (
            "برای سمت‌های سطح واحد الزامی است؛ برای سمت‌های سطح کل کانون خالی می‌ماند."
        )

        members = MemberAssociationMembership.objects.filter(
            ended_at__isnull=True,
            association__is_active=True,
            member_profile__membership_status="active",
            member_profile__user__is_active=True,
        ).select_related("association", "member_profile", "member_profile__user")
        if association_id:
            members = members.filter(association_id=association_id)
        self.fields["member_association_membership"].queryset = members.order_by(
            "member_profile__last_name", "member_profile__first_name", "member_profile__user__username"
        )
        self.fields["member_association_membership"].label = "وکیل یا کارآموز"
        self.fields["member_association_membership"].help_text = "فقط اعضای حرفه‌ای فعال در کانون انتخاب‌شده."

        if self.is_bound:
            member_id = self.data.get(self.add_prefix("member_association_membership"))
            try:
                member_id = int(member_id) if member_id else None
            except (TypeError, ValueError):
                member_id = None
            if member_id:
                member = members.filter(pk=member_id).first()
                if member:
                    member_type = member.member_profile.member_type
                    allowed_position_ids = [
                        position.pk
                        for position in self.fields["position"].queryset
                        if not position.eligible_member_types
                        or member_type in position.eligible_member_types
                    ]
                    self.fields["position"].queryset = self.fields["position"].queryset.filter(
                        pk__in=allowed_position_ids
                    )

            position_id = self.data.get(self.add_prefix("position"))
            try:
                position_id = int(position_id) if position_id else None
            except (TypeError, ValueError):
                position_id = None
            if position_id:
                selected_position = self.fields["position"].queryset.filter(pk=position_id).first()
                if selected_position and selected_position.unit_type:
                    self.fields["unit"].queryset = units.filter(unit_type=selected_position.unit_type)

        if not self.instance.pk:
            self.fields["started_at"].initial = timezone.localdate()

    def _association_id(self, active_associations):
        if self.is_bound:
            raw_value = self.data.get(self.add_prefix("association"))
            try:
                return int(raw_value) if raw_value else None
            except (TypeError, ValueError):
                return None

        if self.instance.pk and self.instance.association_id:
            return self.instance.association_id

        initial_value = self.initial.get("association")
        if getattr(initial_value, "pk", None):
            return initial_value.pk
        if initial_value:
            try:
                return int(initial_value)
            except (TypeError, ValueError):
                pass

        if active_associations.count() == 1:
            return active_associations.values_list("pk", flat=True).first()
        return None

    def clean(self):
        cleaned_data = super().clean()
        member_membership = cleaned_data.get("member_association_membership")
        position = cleaned_data.get("position")
        association = cleaned_data.get("association")
        unit = cleaned_data.get("unit")

        if member_membership is None:
            self.add_error("member_association_membership", "یک وکیل یا کارآموز فعال انتخاب کنید.")
        if position and not position.allow_members:
            self.add_error("position", "این سمت برای وکیل یا کارآموز مجاز نیست.")
        if position and member_membership:
            eligible_types = position.eligible_member_types or []
            actual_type = member_membership.member_profile.member_type
            if eligible_types and actual_type not in eligible_types:
                self.add_error("position", "این سمت برای نوع عضویت انتخاب‌شده مجاز نیست.")
        if association and position and position.association_id != association.pk:
            self.add_error("position", "سمت انتخاب‌شده متعلق به کانون انتخابی نیست.")
        if association and unit and unit.association_id != association.pk:
            self.add_error("unit", "واحد انتخاب‌شده متعلق به کانون انتخابی نیست.")
        if association and member_membership and member_membership.association_id != association.pk:
            self.add_error(
                "member_association_membership",
                "عضویت حرفه‌ای متعلق به کانون انتخابی نیست.",
            )
        return cleaned_data
