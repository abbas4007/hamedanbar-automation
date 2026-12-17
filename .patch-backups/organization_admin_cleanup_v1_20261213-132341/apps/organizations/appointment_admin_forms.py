from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .appointment_models import (
    MemberAssociationMembership,
    OrganizationalAppointment,
    OrganizationalPosition,
)
from .models import Association, OrganizationalUnit, StaffMembership


class OrganizationalPositionAdminForm(forms.ModelForm):
    """Admin form for managing organizational position definitions."""

    class Meta:
        model = OrganizationalPosition
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()

        if not self.instance.pk:
            return cleaned_data

        max_holders = cleaned_data.get("max_active_holders")

        if max_holders is None:
            return cleaned_data

        appointments = OrganizationalAppointment.objects.filter(
            position_id=self.instance.pk,
            ended_at__isnull=True,
            started_at__lte=timezone.localdate(),
        )

        if self.instance.scope == OrganizationalPosition.Scope.ASSOCIATION:
            current_count = appointments.filter(
                unit__isnull=True
            ).count()

            if current_count > max_holders:
                raise ValidationError(
                    "ظرفیت جدید کمتر از تعداد دارندگان فعلی این سمت است."
                )

        else:
            counts = {}

            for appointment in appointments.values_list("unit_id", flat=True):
                counts[appointment] = counts.get(appointment, 0) + 1

            if any(count > max_holders for count in counts.values()):
                raise ValidationError(
                    "ظرفیت جدید کمتر از تعداد دارندگان فعلی یکی از واحدهاست."
                )

        return cleaned_data


class OrganizationalAppointmentAdminForm(forms.ModelForm):
    """
    Form for creating appointments.

    Actual persistence is delegated to assign_appointment service
    by OrganizationalAppointmentAdmin.save_model().
    """

    class Meta:
        model = OrganizationalAppointment
        fields = (
            "association",
            "position",
            "unit",
            "member_association_membership",
            "staff_membership",
            "started_at",
            "notes",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["association"].queryset = Association.objects.filter(
            is_active=True
        )

        self.fields["position"].queryset = OrganizationalPosition.objects.filter(
            is_active=True,
            association__is_active=True,
        ).select_related("association")

        self.fields["unit"].queryset = OrganizationalUnit.objects.filter(
            is_active=True,
            association__is_active=True,
        ).select_related("association")

        self.fields[
            "member_association_membership"
        ].queryset = MemberAssociationMembership.objects.filter(
            ended_at__isnull=True,
            association__is_active=True,
            member_profile__membership_status="active",
            member_profile__user__is_active=True,
        ).select_related(
            "association",
            "member_profile__user",
        )

        self.fields["staff_membership"].queryset = (
            StaffMembership.objects.filter(
                status=StaffMembership.Status.ACTIVE,
                ended_at__isnull=True,
                association__is_active=True,
                user__is_active=True,
            ).select_related("association", "user")
        )

        if not self.instance.pk:
            self.fields["started_at"].initial = timezone.localdate()

    def clean(self):
        cleaned_data = super().clean()

        member_membership = cleaned_data.get(
            "member_association_membership"
        )
        staff_membership = cleaned_data.get("staff_membership")

        if bool(member_membership) == bool(staff_membership):
            raise ValidationError(
                "باید دقیقاً یک وکیل یا یک عضویت کارمندی انتخاب شود."
            )

        association = cleaned_data.get("association")
        position = cleaned_data.get("position")
        unit = cleaned_data.get("unit")

        if association and position:
            if position.association_id != association.pk:
                raise ValidationError(
                    "سمت انتخاب‌شده متعلق به کانون انتخابی نیست."
                )

        if association and unit:
            if unit.association_id != association.pk:
                raise ValidationError(
                    "واحد انتخاب‌شده متعلق به کانون انتخابی نیست."
                )

        if association and member_membership:
            if member_membership.association_id != association.pk:
                raise ValidationError(
                    "عضویت حرفه‌ای متعلق به کانون انتخابی نیست."
                )

        if association and staff_membership:
            if staff_membership.association_id != association.pk:
                raise ValidationError(
                    "عضویت کارمندی متعلق به کانون انتخابی نیست."
                )

        return cleaned_data