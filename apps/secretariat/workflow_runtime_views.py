from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.organizations.models import StaffMembership, UnitAssignment
from .models import Delivery
from .workflow_models import WorkflowRun, WorkflowStage
from .workflow_services import (
    WORKFLOW_LEADERSHIP_CODES,
    can_user_act_on_workflow_delivery,
    get_workflow_run_for_delivery,
    has_workflow_leadership_role,
    has_pending_previous_actor_workflow,
    perform_workflow_action,
    workflow_delivery_ids_for_user,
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
        if has_pending_previous_actor_workflow(user):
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
    delegated_to = forms.ModelChoiceField(
        label = "واگذاری به کارمند", required = False,
        queryset = StaffMembership.objects.none(),
    )

    def __init__(self, *args, run, actor, delivery, **kwargs) :
        super().__init__(*args, **kwargs)
        stage = run.current_stage
        actions = list(stage.allowed_actions or [])
        if not stage.target_unit_id :
            actions = [value for value in actions if value != WorkflowStage.Action.DELEGATE]
        if run.status == WorkflowRun.Status.ON_HOLD :
            actions = [WorkflowStage.Action.RESUME]
            if WorkflowStage.Action.COMMENT in (stage.allowed_actions or []) :
                actions.append(WorkflowStage.Action.COMMENT)
        self.fields["action"].choices = [
            (value, label) for value, label in WorkflowStage.Action.choices if value in actions
        ]
        self.fields["action"].widget.attrs.update({"class" : "form-select"})
        self.fields["delegated_to"].widget.attrs.update({"class" : "form-select"})
        self.fields["description"].widget.attrs.update({"class" : "form-control"})
        if stage.target_unit_id :
            self.fields["delegated_to"].queryset = StaffMembership.objects.filter(
                association_id = run.letter.association_id,
                status = StaffMembership.Status.ACTIVE,
                ended_at__isnull = True,
                user__is_active = True,
                assignments__unit_id = stage.target_unit_id,
                assignments__is_active = True,
                assignments__ended_at__isnull = True,
            ).select_related("user").distinct().order_by("user__last_name", "user__first_name", "pk")
        else :
            self.fields["delegated_to"].widget = forms.HiddenInput()

    def clean(self) :
        cleaned = super().clean()
        if cleaned.get("action") == WorkflowStage.Action.DELEGATE and not cleaned.get("delegated_to") :
            self.add_error("delegated_to", "برای واگذاری، کارمند مقصد را انتخاب کنید.")
        elif cleaned.get("action") != WorkflowStage.Action.DELEGATE :
            cleaned["delegated_to"] = None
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
