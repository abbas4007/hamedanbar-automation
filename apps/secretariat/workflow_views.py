from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.organizations.models import Association

from .workflow_forms import WorkflowDefinitionForm, WorkflowStageFormSet
from .workflow_models import WorkflowDefinition, WorkflowVersion
from .workflow_services import (
    clone_workflow_version,
    create_workflow_definition,
    manageable_associations,
    publish_workflow_version,
    require_workflow_manager,
    set_workflow_enabled,
    set_workflow_default,
)
from django.core.paginator import Paginator


def _associations_for_user(user):
    associations = manageable_associations(user)
    if not associations.exists():
        raise PermissionDenied("برای مدیریت گردش کار، سمت رئیس کانون یا مدیر داخلی لازم است.")
    return associations


def _definition_for_user(user, definition_id):
    associations = _associations_for_user(user)
    definition = get_object_or_404(
        WorkflowDefinition.objects.select_related("association"),
        pk=definition_id,
        association__in=associations,
    )
    require_workflow_manager(user=user, association=definition.association)
    return definition


def _version_for_definition(definition, version_id):
    return get_object_or_404(
        WorkflowVersion.objects.select_related("definition", "definition__association"),
        pk=version_id,
        definition=definition,
    )


@login_required
def workflow_list(request):
    associations = _associations_for_user(request.user)
    definitions = (
        WorkflowDefinition.objects.filter(association__in=associations)
        .select_related("association")
        .prefetch_related("versions")
        .order_by("association__name", "direction", "pk")
    )
    page_obj = Paginator(definitions, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "secretariat/workflows/list.html",
        {"definitions": page_obj.object_list, "page_obj": page_obj},
    )


@login_required
def workflow_create(request):
    associations = _associations_for_user(request.user)
    if request.method == "POST":
        form = WorkflowDefinitionForm(request.POST, association_queryset=associations)
        if form.is_valid():
            try:
                definition, version = create_workflow_definition(
                    association_id=form.cleaned_data["association"].pk,
                    direction=form.cleaned_data["direction"],
                    name=form.cleaned_data["name"],
                    selection_key=form.cleaned_data.get("selection_key"),
                    actor=request.user,
                )
                messages.success(request, "تعریف گردش کار و نسخه پیش‌نویس اولیه ایجاد شد. مراحل آن را تنظیم کنید.")
                return redirect(
                    "secretariat:workflow_version_edit",
                    definition_id=definition.pk,
                    version_id=version.pk,
                )
            except (ValidationError, IntegrityError) as exc:
                for error in getattr(exc, "messages", [str(exc)]):
                    form.add_error(None, error)
    else:
        initial = {}
        if associations.count() == 1:
            initial["association"] = associations.first()
        form = WorkflowDefinitionForm(association_queryset=associations, initial=initial)

    return render(request, "secretariat/workflows/create.html", {"form": form})


@login_required
def workflow_detail(request, definition_id):
    definition = _definition_for_user(request.user, definition_id)
    versions = definition.versions.prefetch_related(
        "stages__target_unit", "stages__target_membership__user", "stages__delegation_unit"
    ).order_by("-version_number")
    active_version = versions.filter(status=WorkflowVersion.Status.ACTIVE).first()
    page_obj = Paginator(versions, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "secretariat/workflows/detail.html",
        {
            "definition": definition,
            "versions": page_obj.object_list,
            "page_obj": page_obj,
            "active_version": active_version,
        },
    )


@login_required
def workflow_version_edit(request, definition_id, version_id):
    definition = _definition_for_user(request.user, definition_id)
    version = _version_for_definition(definition, version_id)
    if version.status != WorkflowVersion.Status.DRAFT:
        messages.error(request, "نسخه منتشرشده قابل ویرایش نیست؛ ابتدا از آن یک نسخه جدید بسازید.")
        return redirect("secretariat:workflow_detail", definition_id=definition.pk)

    formset = WorkflowStageFormSet(
        request.POST or None,
        instance=version,
        prefix="stages",
        association=definition.association,
    )
    if request.method == "POST" and formset.is_valid():
        try:
            with transaction.atomic():
                # Recheck the draft state while writing, preventing a concurrent
                # publish from being overwritten by a stale edit form.
                locked_version = WorkflowVersion.objects.select_for_update().get(pk=version.pk)
                if locked_version.status != WorkflowVersion.Status.DRAFT:
                    raise ValidationError("این نسخه هم‌زمان منتشر شده و دیگر قابل ویرایش نیست.")
                formset.save()
            messages.success(request, "مراحل پیش‌نویس گردش کار ذخیره شد.")
            return redirect("secretariat:workflow_detail", definition_id=definition.pk)
        except (ValidationError, IntegrityError) as exc:
            for error in getattr(exc, "messages", [str(exc)]):
                messages.error(request, error)

    return render(
        request,
        "secretariat/workflows/edit.html",
        {"definition": definition, "version": version, "formset": formset},
    )


@login_required
@require_POST
def workflow_version_publish(request, definition_id, version_id):
    definition = _definition_for_user(request.user, definition_id)
    try:
        version = publish_workflow_version(
            definition_id=definition.pk,
            version_id=version_id,
            actor=request.user,
        )
        messages.success(request, f"نسخه {version.version_number} با موفقیت منتشر شد.")
    except (ValidationError, IntegrityError) as exc:
        for error in getattr(exc, "messages", [str(exc)]):
            messages.error(request, error)
    return redirect("secretariat:workflow_detail", definition_id=definition.pk)


@login_required
@require_POST
def workflow_version_clone(request, definition_id, version_id):
    definition = _definition_for_user(request.user, definition_id)
    try:
        draft = clone_workflow_version(
            definition_id=definition.pk,
            source_version_id=version_id,
            actor=request.user,
            change_note=(request.POST.get("change_note") or "نسخه جدید")[:300],
        )
        messages.success(request, f"پیش‌نویس نسخه {draft.version_number} ساخته شد؛ نسخه قبلی دست‌نخورده باقی ماند.")
        return redirect(
            "secretariat:workflow_version_edit",
            definition_id=definition.pk,
            version_id=draft.pk,
        )
    except (ValidationError, IntegrityError) as exc:
        for error in getattr(exc, "messages", [str(exc)]):
            messages.error(request, error)
    return redirect("secretariat:workflow_detail", definition_id=definition.pk)


@login_required
@require_POST
def workflow_toggle(request, definition_id):
    definition = _definition_for_user(request.user, definition_id)
    try:
        updated = set_workflow_enabled(
            definition_id=definition.pk,
            enabled=not definition.is_enabled,
            actor=request.user,
        )
        messages.success(
            request,
            "گردش کار فعال شد." if updated.is_enabled else "گردش کار غیرفعال شد؛ نسخه‌ها و سوابق حفظ شدند.",
        )
    except (ValidationError, IntegrityError) as exc:
        for error in getattr(exc, "messages", [str(exc)]):
            messages.error(request, error)
    return redirect("secretariat:workflow_detail", definition_id=definition.pk)


@login_required
@require_POST
def workflow_set_default(request, definition_id):
    definition = _definition_for_user(request.user, definition_id)
    try:
        set_workflow_default(definition_id=definition.pk, actor=request.user)
        messages.success(request, "این گردش کار به‌عنوان پیش‌فرض نوع نامه انتخاب شد.")
    except (ValidationError, IntegrityError) as exc:
        for error in getattr(exc, "messages", [str(exc)]):
            messages.error(request, error)
    return redirect("secretariat:workflow_detail", definition_id=definition.pk)
