from django import forms

from apps.organizations.models import OrganizationalUnit

from .normalization import (
    clean_registration_number_display,
    normalize_registration_number,
)
import hashlib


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
    # HMB_ONLINE_REQUEST_ROLE_ROUTING_V1
    """Two-stage destination selector: organizational role, then its holder."""

    recipient_role = forms.ChoiceField(
        label="سمت",
        choices=(),
        widget=forms.Select(attrs={"class": "form-select", "id": "id_recipient_role"}),
        error_messages={"required": "سمت مقصد را انتخاب کنید."},
    )
    recipient_user = forms.ChoiceField(
        label="ارجاع به",
        choices=(),
        widget=forms.Select(attrs={"class": "form-select", "id": "id_recipient_user"}),
        error_messages={"required": "شخص دریافت‌کننده را انتخاب کنید."},
    )
    internal_note = forms.CharField(
        label="توضیح ارجاع (اختیاری)",
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )

    def __init__(self, *args, association_id, current_unit_id=None, submitter_user_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        from django.utils import timezone
        from apps.accounts.managers import EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME
        from apps.organizations.models import StaffMembership, UnitAssignment
        from apps.organizations.appointment_models import OrganizationalAppointment
        from apps.organizations.appointment_permissions import active_organizational_appointments

        role_choices = [("", "انتخاب سمت مقصد")]
        recipient_choices = [("", "ابتدا سمت را انتخاب کنید")]
        role_labels = {}
        groups = {}

        assignments = (
            UnitAssignment.objects.filter(
                membership__association_id=association_id,
                membership__status=StaffMembership.Status.ACTIVE,
                membership__ended_at__isnull=True,
                membership__user__is_active=True,
                membership__user__groups__name__in=(EMPLOYEES_GROUP_NAME, MANAGERS_GROUP_NAME),
                is_active=True,
                ended_at__isnull=True,
                unit__association_id=association_id,
                unit__association__is_active=True,
                unit__is_active=True,
                unit__is_routable=True,
            )
            .exclude(unit_id=current_unit_id)
            .select_related("membership__user", "unit")
            .order_by("title", "unit__name", "membership__user__last_name", "membership__user__first_name", "pk")
            .distinct()
        )

        for assignment in assignments:
            title = (assignment.title or "").strip()
            role_key = f"unit:{assignment.unit_id}:{assignment.role}:{hashlib.sha1(title.encode('utf-8')).hexdigest()[:10]}"
            if role_key not in groups:
                if title:
                    base_title = title
                elif assignment.role == UnitAssignment.Role.UNIT_MANAGER:
                    base_title = "مدیر داخلی"
                else:
                    base_title = "کارمند"
                label = f"{base_title} ـ {assignment.unit.name}"
                groups[role_key] = {"label": label, "assignments": []}
                role_labels[role_key] = label
            groups[role_key]["assignments"].append(assignment)

        for role_key, group in groups.items():
            role_choices.append((role_key, group["label"]))
            seen_users = set()
            for assignment in group["assignments"]:
                user = assignment.membership.user
                if user.pk in seen_users:
                    continue
                seen_users.add(user.pk)
                full_name = user.get_full_name().strip() or user.get_username()
                if user.pk == submitter_user_id:
                    continue
                recipient_choices.append((f"{role_key}::u:{assignment.pk}", full_name))

        # A President is a professional member appointment, not a staff/unit assignment.
        today = timezone.localdate()
        president_candidates = (
            OrganizationalAppointment.objects.filter(
                association_id=association_id,
                position__code__iexact="president",
                position__is_active=True,
                ended_at__isnull=True,
                started_at__lte=today,
                unit__isnull=True,
                member_association_membership__isnull=False,
                member_association_membership__ended_at__isnull=True,
                member_association_membership__association_id=association_id,
                member_association_membership__member_profile__membership_status="active",
                member_association_membership__member_profile__user__is_active=True,
            )
            .select_related("position", "member_association_membership__member_profile__user")
            .order_by("pk")
        )
        for appointment in president_candidates:
            holder = appointment.member_association_membership.member_profile.user
            if holder.pk == submitter_user_id:
                continue
            valid = active_organizational_appointments(
                holder,
                association=association_id,
                position_code="president",
            )
            if not any(item.pk == appointment.pk for item in valid):
                continue
            role_key = f"president:{appointment.pk}"
            role_label = appointment.position_title_snapshot or appointment.position.title or "رئیس کانون"
            role_choices.append((role_key, role_label))
            full_name = holder.get_full_name().strip() or holder.get_username()
            recipient_choices.append((f"{role_key}::p:{appointment.pk}", full_name))

        self.fields["recipient_role"].choices = role_choices
        self.fields["recipient_user"].choices = recipient_choices
        self._association_id = association_id
        self._current_unit_id = current_unit_id
        self._submitter_user_id = submitter_user_id

    def clean(self):
        cleaned = super().clean()
        role_key = cleaned.get("recipient_role") or ""
        target_value = cleaned.get("recipient_user") or ""
        if not role_key or not target_value:
            return cleaned
        if not target_value.startswith(role_key + "::"):
            self.add_error("recipient_user", "شخص انتخاب‌شده با سمت مقصد مطابقت ندارد.")
            return cleaned

        from django.utils import timezone
        from apps.organizations.models import StaffMembership, UnitAssignment
        from apps.organizations.appointment_models import OrganizationalAppointment
        from apps.organizations.appointment_permissions import active_organizational_appointments

        target = target_value.split("::", 1)[1]
        kind, _, raw_id = target.partition(":")
        if not raw_id.isdigit():
            self.add_error("recipient_user", "مقصد انتخاب‌شده معتبر نیست.")
            return cleaned

        if kind == "u" and role_key.startswith("unit:"):
            assignment = UnitAssignment.objects.filter(
                pk=int(raw_id),
                membership__association_id=self._association_id,
                membership__status=StaffMembership.Status.ACTIVE,
                membership__ended_at__isnull=True,
                membership__user__is_active=True,
                is_active=True,
                ended_at__isnull=True,
                unit__association_id=self._association_id,
                unit__association__is_active=True,
                unit__is_active=True,
                unit__is_routable=True,
            ).select_related("unit", "membership__user").first()
            if assignment is None:
                self.add_error("recipient_user", "انتساب این کارمند دیگر فعال یا معتبر نیست.")
                return cleaned
            expected_key = f"unit:{assignment.unit_id}:{assignment.role}:{hashlib.sha1((assignment.title or '').strip().encode('utf-8')).hexdigest()[:10]}"
            if expected_key != role_key:
                self.add_error("recipient_user", "سمت انتخاب‌شده با انتساب فعلی کارمند مطابقت ندارد.")
                return cleaned
            if assignment.unit_id == self._current_unit_id:
                self.add_error("recipient_user", "ارجاع به همان واحد فعلی مجاز نیست.")
                return cleaned
            if assignment.membership.user_id == self._submitter_user_id:
                self.add_error("recipient_user", "ارجاع درخواست به ثبت‌کننده همان درخواست مجاز نیست.")
                return cleaned
            cleaned["target_kind"] = "unit"
            cleaned["recipient_assignment"] = assignment
            cleaned["recipient_unit"] = assignment.unit
            cleaned["recipient_user_object"] = assignment.membership.user
            return cleaned

        if kind == "p" and role_key.startswith("president:"):
            appointment = OrganizationalAppointment.objects.filter(
                pk=int(raw_id),
                association_id=self._association_id,
                position__code__iexact="president",
                position__is_active=True,
                ended_at__isnull=True,
                started_at__lte=timezone.localdate(),
                unit__isnull=True,
                member_association_membership__isnull=False,
                member_association_membership__ended_at__isnull=True,
                member_association_membership__association_id=self._association_id,
                member_association_membership__member_profile__membership_status="active",
                member_association_membership__member_profile__user__is_active=True,
            ).select_related("member_association_membership__member_profile__user").first()
            if appointment is None:
                self.add_error("recipient_user", "انتصاب فعال رئیس کانون پیدا نشد.")
                return cleaned
            holder = appointment.member_association_membership.member_profile.user
            active = active_organizational_appointments(holder, association=self._association_id, position_code="president")
            if not any(item.pk == appointment.pk for item in active):
                self.add_error("recipient_user", "انتصاب ریاست معتبر یا فعال نیست.")
                return cleaned
            if holder.pk == self._submitter_user_id:
                self.add_error("recipient_user", "رئیس کانون نمی‌تواند درخواست شخصی خودش را دریافت کند.")
                return cleaned
            cleaned["target_kind"] = "president"
            cleaned["recipient_appointment"] = appointment
            cleaned["recipient_user_object"] = holder
            return cleaned

        self.add_error("recipient_user", "نوع مقصد با سمت انتخاب‌شده سازگار نیست.")
        return cleaned

    def clean_internal_note(self):
        return (self.cleaned_data.get("internal_note") or "").strip()





from .online_request_models import OnlineRequestAction


class OnlineRequestInstructionForm(forms.Form):
    body = forms.CharField(
        label="متن دستور رئیس",
        min_length=10,
        max_length=10000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 5, "id": "id_instruction_body"}),
        error_messages={"required": "متن دستور الزامی است."},
    )

    def clean_body(self):
        value = (self.cleaned_data.get("body") or "").strip()
        if len(value) < 10:
            raise forms.ValidationError("متن دستور باید حداقل ۱۰ نویسه باشد.")
        return value


class OnlineRequestEmployeeReportForm(forms.Form):
    body = forms.CharField(
        label="گزارش اقدام انجام‌شده",
        min_length=10,
        max_length=10000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 5, "id": "id_report_body"}),
        error_messages={"required": "متن گزارش الزامی است."},
    )

    def clean_body(self):
        value = (self.cleaned_data.get("body") or "").strip()
        if len(value) < 10:
            raise forms.ValidationError("گزارش اقدام باید حداقل ۱۰ نویسه باشد.")
        return value


class OnlineRequestPresidentDecisionForm(forms.Form):
    decision = forms.ChoiceField(
        label="تصمیم نهایی",
        choices=OnlineRequestAction.Decision.choices,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    body = forms.CharField(
        label="شرح تصمیم / مستندات (در صورت نیاز)",
        required=False,
        max_length=5000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4, "id": "id_decision_body"}),
    )

    def clean(self):
        cleaned = super().clean()
        decision = cleaned.get("decision")
        body = (cleaned.get("body") or "").strip()
        minimums = {
            OnlineRequestAction.Decision.CLOSE: 5,
            OnlineRequestAction.Decision.REJECT: 5,
            OnlineRequestAction.Decision.RETURN_FOR_CORRECTION: 10,
        }
        minimum = minimums.get(decision, 0)
        if len(body) < minimum:
            self.add_error("body", f"برای این تصمیم، توضیح حداقل {minimum} نویسه‌ای الزامی است.")
        cleaned["body"] = body
        return cleaned


# HMB_ONLINE_REQUEST_ACTION_WORKFLOW_V1
