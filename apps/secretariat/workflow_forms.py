from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment

from .workflow_models import WorkflowDefinition, WorkflowStage, WorkflowVersion

BOOTSTRAP_INPUT = {"class": "form-control"}
BOOTSTRAP_SELECT = {"class": "form-select"}


class WorkflowDefinitionForm(forms.ModelForm):
    association = forms.ModelChoiceField(
        label="کانون", queryset=Association.objects.none(),
        widget=forms.Select(attrs=BOOTSTRAP_SELECT),
    )
    direction = forms.ChoiceField(
        label="نوع نامه", choices=WorkflowDefinition.Direction.choices,
        widget=forms.Select(attrs=BOOTSTRAP_SELECT),
    )
    name = forms.CharField(
        label="عنوان گردش کار", max_length=150,
        widget=forms.TextInput(attrs={**BOOTSTRAP_INPUT, "placeholder": "مثلاً گردش کار نامه‌های وارده"}),
    )
    selection_key = forms.SlugField(
        label="کلید انتخاب برنامه‌ای", max_length=64, required=False,
        widget=forms.TextInput(attrs={**BOOTSTRAP_INPUT, "dir": "ltr", "placeholder": "مثلاً legal_review"}),
        help_text="برای ساخت چند گردش کار از یک نوع نامه، برای گردش‌های غیراصلی یک کلید انگلیسی یکتا تعیین کنید.",
    )

    class Meta:
        model = WorkflowDefinition
        fields = ("association", "direction", "name", "selection_key")

    def __init__(self, *args, association_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if association_queryset is not None:
            self.fields["association"].queryset = association_queryset

    def clean(self):
        cleaned = super().clean()
        association = cleaned.get("association")
        direction = cleaned.get("direction")
        key = cleaned.get("selection_key")
        if association and direction:
            siblings = WorkflowDefinition.objects.filter(association=association, direction=direction)
            if siblings.exists() and not key:
                self.add_error("selection_key", "برای تعریف گردش کار دوم یا بعدی از همین نوع نامه، این کلید الزامی است.")
        return cleaned


class StaffMembershipChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        full_name = obj.user.get_full_name().strip() or obj.user.username
        number = obj.employee_number or "بدون شماره پرسنلی"
        return f"{full_name} — {number}"


class WorkflowStageForm(forms.ModelForm):
    position = forms.IntegerField(
        label="ترتیب", min_value=1, max_value=30,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 30}),
        help_text="شماره مراحل را از ۱ و بدون فاصله وارد کنید.",
    )
    assignee_role = forms.ChoiceField(
        label="مسئول مرحله",
        choices=(("", "— انتخاب نوع مسئول —"), *WorkflowStage.AssigneeRole.choices),
        required=False, widget=forms.Select(attrs={**BOOTSTRAP_SELECT, "class": "form-select js-assignee-role"}),
    )
    target_unit = forms.ModelChoiceField(
        label="واحد مسئول", queryset=OrganizationalUnit.objects.none(), required=False,
        empty_label="— انتخاب واحد سازمانی —", widget=forms.Select(attrs={**BOOTSTRAP_SELECT, "class": "form-select js-target-unit"}),
        help_text="فهرست از واحدهای فعال همین کانون خوانده می‌شود؛ واحدهای جدید به‌صورت خودکار قابل انتخاب هستند.",
    )
    target_membership = StaffMembershipChoiceField(
        label="کارمند مسئول مشخص", queryset=StaffMembership.objects.none(), required=False,
        empty_label="— انتخاب کارمند فعال —", widget=forms.Select(attrs={**BOOTSTRAP_SELECT, "class": "form-select js-target-membership"}),
    )
    delegation_unit = forms.ModelChoiceField(
        label="محدودیت واحد مقصد واگذاری (اختیاری)", queryset=OrganizationalUnit.objects.none(), required=False,
        empty_label="— انتخاب واحد برای واگذاری —",
        widget=forms.Select(attrs={**BOOTSTRAP_SELECT, "class": "form-select js-delegation-unit"}),
        help_text="اختیاری است؛ در صورت خالی‌بودن، رئیس یا مدیر داخلی هنگام صدور دستور واحد مقصد را انتخاب می‌کند.",
    )
    due_days = forms.IntegerField(
        label="مهلت رسیدگی (روز)", min_value=0, max_value=365, required=True,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": 0, "max": 365}),
        help_text="صفر یعنی بدون مهلت زمانی.",
    )
    allowed_actions = forms.MultipleChoiceField(
        label="اقدام‌های مجاز",
        choices=tuple(
            choice for choice in WorkflowStage.Action.choices
            if choice[0] != WorkflowStage.Action.COMPLETE_DELEGATION
        ),
        required=True,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )
    name = forms.CharField(
        label="عنوان مرحله", max_length=150,
        widget=forms.TextInput(attrs={**BOOTSTRAP_INPUT, "placeholder": "مثلاً بررسی حقوقی"}),
    )
    instructions = forms.CharField(
        label="توضیح برای مسئول مرحله", required=False,
        widget=forms.Textarea(attrs={**BOOTSTRAP_INPUT, "rows": 2}),
    )

    class Meta:
        model = WorkflowStage
        fields = ("position", "name", "assignee_role", "target_unit", "target_membership", "delegation_unit", "due_days", "allowed_actions", "instructions")

    def __init__(self, *args, association=None, **kwargs):
        self.association = association
        super().__init__(*args, **kwargs)
        if association is None and self.instance.pk:
            association = self.instance.version.definition.association
        self.association = association
        if association is not None:
            active_units = OrganizationalUnit.objects.filter(
                association=association,
                is_active=True,
                association__is_active=True,
                is_routable=True,
            ).order_by("name")
            self.fields["target_unit"].queryset = active_units
            self.fields["delegation_unit"].queryset = active_units
            memberships = StaffMembership.objects.filter(
                association=association,
                status=StaffMembership.Status.ACTIVE,
                ended_at__isnull=True,
                user__is_active=True,
            ).select_related("user").order_by("user__last_name", "user__first_name", "employee_number")
            unit_value = None
            if self.is_bound:
                unit_value = self.data.get(self.add_prefix("target_unit"))
            elif self.instance.pk:
                unit_value = self.instance.target_unit_id
            if unit_value:
                memberships = memberships.filter(assignments__unit_id=unit_value, assignments__is_active=True, assignments__ended_at__isnull=True).distinct()
            self.fields["target_membership"].queryset = memberships
        if self.instance.pk:
            self.initial["allowed_actions"] = list(self.instance.allowed_actions or [])
        else:
            self.initial.setdefault("assignee_role", "")

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("assignee_role")
        unit = cleaned.get("target_unit")
        membership = cleaned.get("target_membership")
        delegation_unit = cleaned.get("delegation_unit")
        actions = cleaned.get("allowed_actions") or []
        unit_roles = (WorkflowStage.AssigneeRole.UNIT, WorkflowStage.AssigneeRole.UNIT_MANAGER, WorkflowStage.AssigneeRole.UNIT_STAFF)
        association_roles = (WorkflowStage.AssigneeRole.PRESIDENT, WorkflowStage.AssigneeRole.INTERNAL_MANAGER, WorkflowStage.AssigneeRole.PREVIOUS_ACTOR)
        delegation_roles = (WorkflowStage.AssigneeRole.PRESIDENT, WorkflowStage.AssigneeRole.INTERNAL_MANAGER)
        specific = WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE
        if not role and (cleaned.get("name") or "").strip():
            self.add_error("assignee_role", "نوع مسئول مرحله را انتخاب کنید.")
        elif role in unit_roles and unit is None:
            self.add_error("target_unit", "برای این نوع مسئولیت، انتخاب واحد الزامی است.")
        elif role in association_roles and (unit is not None or membership is not None):
            self.add_error("target_unit", "برای سمت‌های سراسری یا ارجاع‌دهنده قبلی، واحد یا کارمند مشخص انتخاب نکنید.")
        elif role == specific and membership is None:
            self.add_error("target_membership", "برای مسئول مشخص، یک کارمند فعال انتخاب کنید.")
        elif role != specific and membership is not None:
            self.add_error("target_membership", "این فیلد فقط برای نوع مسئولیت کارمند مشخص استفاده می‌شود.")
        if role in delegation_roles and delegation_unit is not None and self.association is not None:
            if delegation_unit.association_id != self.association.pk or not delegation_unit.is_active:
                self.add_error("delegation_unit", "واحد مقصد باید فعال و متعلق به همین کانون باشد.")
        elif role not in delegation_roles and delegation_unit is not None:
            self.add_error("delegation_unit", "این فیلد فقط برای مرحله رئیس کانون یا مدیر داخلی مجاز است.")
        if role == specific and membership is not None and unit is not None:
            if not UnitAssignment.objects.filter(membership=membership, unit=unit, is_active=True, ended_at__isnull=True).exists():
                self.add_error("target_membership", "کارمند انتخاب‌شده به واحد انتخاب‌شده منتسب نیست.")
        if not actions:
            self.add_error("allowed_actions", "حداقل یک اقدام مجاز انتخاب کنید.")
        return cleaned


class BaseWorkflowStageFormSet(BaseInlineFormSet):
    def __init__(self, *args, association=None, **kwargs):
        self.association = association
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs["association"] = self.association
        return kwargs

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        positions = []
        for form in self.forms:
            if not getattr(form, "cleaned_data", None) or form.cleaned_data.get("DELETE"):
                continue
            if not form.cleaned_data.get("name"):
                continue
            position = form.cleaned_data.get("position")
            if position is not None:
                positions.append(position)
        if len(positions) != len(set(positions)):
            raise forms.ValidationError("ترتیب مراحل تکراری است؛ برای هر مرحله یک شماره یکتا تعیین کنید.")


WorkflowStageFormSet = inlineformset_factory(
    WorkflowVersion, WorkflowStage, form=WorkflowStageForm, formset=BaseWorkflowStageFormSet,
    fields=("position", "name", "assignee_role", "target_unit", "target_membership", "delegation_unit", "due_days", "allowed_actions", "instructions"),
    extra=6, can_delete=True, max_num=30, validate_max=True,
)
