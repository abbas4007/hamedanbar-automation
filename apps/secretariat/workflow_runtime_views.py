from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.organizations.models import OrganizationalUnit, StaffMembership, UnitAssignment
from apps.organizations.appointment_permissions import active_unit_appointment_ids
from .models import Delivery
from .workflow_models import WorkflowRun, WorkflowStage
from .workflow_services import (
    WORKFLOW_LEADERSHIP_CODES,
    can_user_act_on_workflow_delivery,
    get_workflow_run_for_delivery,
    has_workflow_leadership_role,
    has_pending_previous_actor_workflow,
    perform_workflow_action,
    start_secretariat_president_review,
    workflow_delivery_ids_for_user,
    is_online_request_owner,
    delegated_membership_for_delivery,
)
from apps.members.models import MemberProfile
from django.core.paginator import Paginator
from .confidentiality import can_view_confidential_delivery_content


def _require_workflow_staff(user) :
    """Authorize employees and currently appointed association leadership.

    A professional member is not granted staff-portal access merely because
    they have a MemberProfile. A member President/Internal Manager is allowed
    only while a valid association-level appointment exists; the exact task
    and stage permissions are checked separately for every delivery.
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False) :
        raise PermissionDenied("حساب کاربری فعال نیست.")

    if has_workflow_leadership_role(
        user,
        role_codes=WORKFLOW_LEADERSHIP_CODES,
    ) :
        return

    if MemberProfile.objects.filter(user_id = user.pk).exists() :
        if has_pending_previous_actor_workflow(user) or active_unit_appointment_ids(user):
            return
        raise PermissionDenied("حساب وکیل یا کارآموز به کارتابل کارکنان دسترسی ندارد.")

    has_active_staff_membership = StaffMembership.objects.filter(
        user = user,
        status = StaffMembership.Status.ACTIVE,
        ended_at__isnull = True,
        association__is_active = True,
    ).exists()
    if not has_active_staff_membership :
        raise PermissionDenied("حساب شما همکاری فعال با کانون ندارد.")


class WorkflowRuntimeActionForm(forms.Form) :
    action = forms.ChoiceField(label = "اقدام", choices = ())
    description = forms.CharField(
        label = "توضیحات / علت اقدام", required = False,
        widget = forms.Textarea(attrs = {"rows" : 4, "class" : "form-control"}),
    )
    delegation_unit = forms.ModelChoiceField(
        label="واحد مقصد دستور", required=False,
        queryset=OrganizationalUnit.objects.none(),
        empty_label="— انتخاب واحد مقصد —",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    delegated_to = forms.ModelChoiceField(
        label = "واگذاری به کارمند", required = False,
        queryset = StaffMembership.objects.none(),
        help_text="پس از انتخاب واحد مقصد، فهرست کارکنان فعال همان واحد نمایش داده می‌شود.",
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, run, actor, delivery, **kwargs) :
        super().__init__(*args, **kwargs)
        self.is_request_owner = is_online_request_owner(actor=actor, letter_id=run.letter_id)
        stage = run.current_stage
        self.delegated_membership = delegated_membership_for_delivery(
            actor=actor, run=run, delivery=delivery
        )
        self.is_delegated_employee = self.delegated_membership is not None
        actions = list(stage.allowed_actions or [])
        leadership_roles = (
            WorkflowStage.AssigneeRole.PRESIDENT,
            WorkflowStage.AssigneeRole.INTERNAL_MANAGER,
        )
        self.is_leadership_stage = (
            stage.assignee_role in leadership_roles and not self.is_delegated_employee
        )
        if not self.is_leadership_stage and not stage.target_unit_id:
            actions = [value for value in actions if value != WorkflowStage.Action.DELEGATE]
        if run.status == WorkflowRun.Status.ON_HOLD:
            actions = [WorkflowStage.Action.RESUME]
            if WorkflowStage.Action.COMMENT in (stage.allowed_actions or []):
                actions.append(WorkflowStage.Action.COMMENT)
        if self.is_request_owner:
            actions = [
                value for value in actions
                if value in (WorkflowStage.Action.DELEGATE, WorkflowStage.Action.COMMENT, WorkflowStage.Action.RESUME)
            ]
        if self.is_delegated_employee:
            # Delegatees submit findings only; the President keeps all final
            # authority (approve/reject/refer/return) at the parent delivery.
            actions = [WorkflowStage.Action.COMPLETE_DELEGATION]
            if WorkflowStage.Action.COMMENT in (stage.allowed_actions or []):
                actions.append(WorkflowStage.Action.COMMENT)
        self.fields["action"].choices = [
            (value, label) for value, label in WorkflowStage.Action.choices if value in actions
        ]
        self.fields["action"].widget.attrs.update({"class" : "form-select"})
        self.fields["delegated_to"].widget.attrs.update({"class" : "form-select"})
        self.fields["description"].widget.attrs.update({"class" : "form-control"})

        if self.is_delegated_employee:
            self.fields["delegation_unit"].widget = forms.HiddenInput()
            self.fields["delegated_to"].widget = forms.HiddenInput()
            self.fields["delegated_to"].queryset = StaffMembership.objects.none()

        active_units = OrganizationalUnit.objects.filter(
            association_id=run.letter.association_id,
            association__is_active=True,
            is_active=True,
            is_routable=True,
        ).order_by("name")
        if self.is_leadership_stage:
            if stage.delegation_unit_id:
                active_units = active_units.filter(pk=stage.delegation_unit_id)
            self.fields["delegation_unit"].queryset = active_units
            if stage.delegation_unit_id:
                self.initial["delegation_unit"] = stage.delegation_unit_id
            unit_value = (
                self.data.get(self.add_prefix("delegation_unit"))
                if self.is_bound else stage.delegation_unit_id
            )
        else:
            self.fields["delegation_unit"].widget = forms.HiddenInput()
            unit_value = stage.target_unit_id

        employees = StaffMembership.objects.filter(
            association_id=run.letter.association_id,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            user__is_active=True,
            assignments__is_active=True,
            assignments__ended_at__isnull=True,
            assignments__unit__is_active=True,
            assignments__unit__association_id=run.letter.association_id,
        )
        if unit_value:
            employees = employees.filter(assignments__unit_id=unit_value)
        elif self.is_leadership_stage:
            # Require choosing the target unit first. On the returned bound
            # form, the employee list is scoped to that validated unit.
            employees = employees.none()
        self.fields["delegated_to"].queryset = employees.exclude(
            user_id=actor.pk
        ).select_related("user").distinct().order_by(
            "user__last_name", "user__first_name", "pk"
        )

    def clean(self) :
        cleaned = super().clean()
        if cleaned.get("action") == WorkflowStage.Action.DELEGATE and not cleaned.get("delegated_to"):
            self.add_error("delegated_to", "برای واگذاری، کارمند مقصد را انتخاب کنید.")
        elif cleaned.get("action") != WorkflowStage.Action.DELEGATE:
            cleaned["delegated_to"] = None
        if cleaned.get("action") == WorkflowStage.Action.DELEGATE and self.is_leadership_stage and not cleaned.get("delegation_unit"):
            self.add_error("delegation_unit", "برای صدور دستور، واحد مقصد را انتخاب کنید.")
        if cleaned.get("action") in (
            WorkflowStage.Action.DELEGATE,
            WorkflowStage.Action.COMPLETE_DELEGATION,
        ) and not (cleaned.get("description") or "").strip():
            self.add_error("description", "متن دستور یا گزارش بررسی را وارد کنید.")
        if self.is_delegated_employee and cleaned.get("action") not in (
            WorkflowStage.Action.COMPLETE_DELEGATION, WorkflowStage.Action.COMMENT,
        ):
            self.add_error("action", "کارمند ارجاع‌گیرنده فقط می‌تواند گزارش بررسی ثبت کند.")
        if self.is_request_owner and cleaned.get("action") not in (
            WorkflowStage.Action.DELEGATE, WorkflowStage.Action.COMMENT, WorkflowStage.Action.RESUME,
        ):
            self.add_error("action", "در درخواست شخصی، فقط واگذاری یا اقدام غیرتصمیمی مجاز است.")
        return cleaned


@login_required
def workflow_my_tasks(request) :
    _require_workflow_staff(request.user)
    delivery_ids = workflow_delivery_ids_for_user(request.user)
    deliveries = (
        Delivery.objects.filter(pk__in = delivery_ids)
        .select_related("letter", "recipient_unit", "recipient_user")
        .prefetch_related("current_workflow_runs__current_stage")
        .order_by("-sent_at", "-pk")
    )
    page_obj = Paginator(deliveries, 25).get_page(request.GET.get('page'))
    return render(request, "secretariat/workflows/my_tasks.html",
                  {'deliveries' : page_obj.object_list, 'page_obj' : page_obj})


@login_required
@require_http_methods(["GET", "POST"])
def workflow_delivery_action(request, delivery_id) :
    _require_workflow_staff(request.user)

    delivery = get_object_or_404(
        Delivery.objects.select_related(
            "letter",
            "recipient_unit",
            "recipient_user",
            "parent_delivery",
        ),
        pk = delivery_id,
    )

    run = get_workflow_run_for_delivery(delivery)

    if run is None or run.current_stage_id is None :
        raise PermissionDenied(
            "این ارجاع، مرحله جاری یک گردش کار فعال نیست."
        )

    if can_user_act_on_workflow_delivery(
            delivery = delivery,
            actor = request.user,
    ) is not True :
        raise PermissionDenied(
            "شما مسئول مجاز مرحله جاری این گردش کار نیستید."
        )

    if not can_view_confidential_delivery_content(
            actor = request.user,
            delivery = delivery,
    ) :
        raise PermissionDenied(
            "شما مجاز به مشاهده یا اقدام روی محتوای این نامه محرمانه نیستید."
        )
    if request.method == "POST" :
        form = WorkflowRuntimeActionForm(request.POST, run = run, actor = request.user, delivery = delivery)
        if form.is_valid() :
            try :
                _run, next_delivery = perform_workflow_action(
                    delivery_id = delivery.pk,
                    actor = request.user,
                    action = form.cleaned_data["action"],
                    description = form.cleaned_data["description"],
                    delegated_membership_id = (
                        form.cleaned_data["delegated_to"].pk
                        if form.cleaned_data.get("delegated_to") else None
                    ),
                    delegated_unit_id=(
                        form.cleaned_data["delegation_unit"].pk
                        if form.cleaned_data.get("delegation_unit") else None
                    ),
                    ip_address = request.META.get("REMOTE_ADDR") or None,
                    user_agent = request.META.get("HTTP_USER_AGENT", "")[:500],
                )
                messages.success(request, "اقدام گردش کار با موفقیت ثبت شد.")
                return redirect("secretariat:workflow_my_tasks")
            except (ValidationError, PermissionDenied) as exc :
                if isinstance(exc, ValidationError) :
                    for message in exc.messages :
                        messages.error(request, message)
                else :
                    raise
    else :
        form = WorkflowRuntimeActionForm(run = run, actor = request.user, delivery = delivery)

    return render(request, "secretariat/workflows/runtime_action.html", {
        "run" : run,
        "delivery" : delivery,
        "stage" : run.current_stage,
        "form" : form,
        "cancel_url" : reverse("secretariat:delivery_detail", args = (delivery.pk,)),
    })

# HMB_SECRETARIAT_PRESIDENT_SEND_TO_PRESIDENT_V1
@login_required
@require_http_methods(["POST"])
def workflow_send_to_president(request, delivery_id):
    """Selectively send one eligible registered Secretariat intake to the President."""
    _require_workflow_staff(request.user)
    delivery = get_object_or_404(
        Delivery.objects.select_related("letter", "recipient_unit", "recipient_user"),
        pk=delivery_id,
    )
    try:
        start_secretariat_president_review(
            delivery_id=delivery.pk,
            actor=request.user,
            description=(request.POST.get("description") or "").strip(),
        )
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
        return redirect("secretariat:delivery_detail", pk=delivery.pk)
    messages.success(request, "نامه با موفقیت به کارتابل رئیس کانون ارجاع شد.")
    return redirect("secretariat:inbox")
