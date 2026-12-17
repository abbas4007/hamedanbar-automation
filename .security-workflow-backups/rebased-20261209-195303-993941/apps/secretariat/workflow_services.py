"""Business rules for configuring and publishing versioned workflows."""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from datetime import timedelta

from django.db.models import Max
from django.utils import timezone

from apps.organizations.leadership_permissions import active_association_leadership
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.models import Association, StaffMembership, UnitAssignment

from .workflow_models import (
    WorkflowActionLog, WorkflowDefinition, WorkflowStage, WorkflowVersion, WorkflowRun,
)
from .models import Delivery, DeliveryEvent
from django.db.models import Exists, OuterRef

MANAGEMENT_ROLES = (
    AssociationLeadershipAssignment.Role.PRESIDENT,
    AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
)


def manageable_associations(user):
    """Associations the caller may administer workflows for."""
    if user is None or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return Association.objects.none()
    if getattr(user, "is_superuser", False):
        return Association.objects.filter(is_active=True).order_by("name")

    association_ids = active_association_leadership(user).filter(
        role__in=MANAGEMENT_ROLES,
    ).values_list("association_id", flat=True)
    return Association.objects.filter(is_active=True, pk__in=association_ids).order_by("name")


def require_workflow_manager(*, user, association):
    if user is None or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied("برای مدیریت گردش کار باید وارد سامانه شوید.")
    if getattr(user, "is_superuser", False):
        return True
    if not active_association_leadership(user, association).filter(role__in=MANAGEMENT_ROLES).exists():
        raise PermissionDenied("فقط رئیس کانون یا مدیر داخلی مجاز به تنظیم گردش کار این کانون است.")
    return True


@transaction.atomic
def create_workflow_definition(*, association_id, direction, name, actor, selection_key=None):
    association = Association.objects.select_for_update().get(pk=association_id)
    require_workflow_manager(user=actor, association=association)

    if not association.is_active:
        raise ValidationError("برای کانون غیرفعال نمی‌توان گردش کار جدید ساخت.")
    if direction not in WorkflowDefinition.Direction.values:
        raise ValidationError({"direction": "نوع نامه انتخاب‌شده معتبر نیست."})

    siblings = WorkflowDefinition.objects.select_for_update(
        of = ("self",)
    ).filter(
        association = association,
        direction = direction,
    )
    has_sibling = siblings.exists()
    if has_sibling and not siblings.filter(is_default=True).exists():
        # Backward compatibility: a workflow created before the default flag
        # existed should keep serving as default once a second workflow is added.
        active_version_exists = WorkflowVersion.objects.filter(
            definition_id = OuterRef("pk"),
            status = WorkflowVersion.Status.ACTIVE,
        )

        legacy_active = (
            siblings.filter(is_enabled = True)
            .filter(Exists(active_version_exists))
            .order_by("pk")
            .first()
        )
        if legacy_active is not None:
            WorkflowDefinition.objects.filter(pk=legacy_active.pk).update(is_default=True)
    selection_key = (selection_key or "").strip() or None
    if has_sibling and not selection_key:
        raise ValidationError({"selection_key": "برای ساخت گردش کار دوم یا بعدی از همین نوع نامه، کلید انتخاب برنامه‌ای وارد کنید."})
    try:
        definition = WorkflowDefinition.objects.create(
            association=association,
            direction=direction,
            name=(name or "").strip(),
            selection_key=selection_key,
            is_default=not has_sibling,
            is_enabled=True,
            created_by=actor,
        )
    except IntegrityError as exc:
        raise ValidationError("برای این کانون و نوع نامه، قبلاً یک تعریف گردش کار ساخته شده است.") from exc

    version = WorkflowVersion.objects.create(
        definition=definition,
        version_number=1,
        status=WorkflowVersion.Status.DRAFT,
        created_by=actor,
        change_note="نسخه اولیه",
    )
    return definition, version


@transaction.atomic
def clone_workflow_version(*, definition_id, source_version_id, actor, change_note=""):
    definition = WorkflowDefinition.objects.select_for_update().select_related("association").get(
        pk=definition_id
    )
    require_workflow_manager(user=actor, association=definition.association)
    source = WorkflowVersion.objects.select_for_update().get(
        pk=source_version_id,
        definition=definition,
    )
    if source.status not in (WorkflowVersion.Status.ACTIVE, WorkflowVersion.Status.RETIRED):
        raise ValidationError("برای ساخت نسخه جدید، یک نسخه منتشرشده یا منسوخ‌شده را انتخاب کنید.")

    last_number = definition.versions.aggregate(value=Max("version_number"))["value"] or 0
    draft = WorkflowVersion.objects.create(
        definition=definition,
        version_number=last_number + 1,
        status=WorkflowVersion.Status.DRAFT,
        created_by=actor,
        change_note=(change_note or "نسخه جدید بر پایه نسخه قبلی")[:300],
    )

    for stage in source.stages.select_related("target_unit").order_by("position", "pk"):
        WorkflowStage.objects.create(
            version=draft,
            position=stage.position,
            name=stage.name,
            assignee_role=stage.assignee_role,
            target_unit=stage.target_unit,
            target_membership=stage.target_membership,
            due_days=stage.due_days,
            allowed_actions=list(stage.allowed_actions or []),
            instructions=stage.instructions,
        )
    return draft


@transaction.atomic
def publish_workflow_version(*, definition_id, version_id, actor):
    definition = WorkflowDefinition.objects.select_for_update().select_related("association").get(
        pk=definition_id
    )
    require_workflow_manager(user=actor, association=definition.association)
    if not definition.association.is_active:
        raise ValidationError("انتشار گردش کار برای کانون غیرفعال مجاز نیست.")

    version = WorkflowVersion.objects.select_for_update().get(
        pk=version_id,
        definition=definition,
    )
    if version.status != WorkflowVersion.Status.DRAFT:
        raise ValidationError("فقط نسخه پیش‌نویس قابل انتشار است.")

    stages = list(
        version.stages.select_for_update(of = ("self",))
        .select_related("target_unit")
        .order_by("position", "pk")
    )
    if not stages:
        raise ValidationError("برای انتشار گردش کار، حداقل یک مرحله تعریف کنید.")
    if len(stages) > 30:
        raise ValidationError("هر گردش کار حداکثر می‌تواند ۳۰ مرحله داشته باشد.")

    positions = [stage.position for stage in stages]
    if positions != list(range(1, len(stages) + 1)):
        raise ValidationError("ترتیب مراحل باید پیوسته و از عدد ۱ شروع شود؛ شماره مراحل را اصلاح کنید.")

    for stage in stages:
        stage.full_clean()

    active_version = WorkflowVersion.objects.select_for_update().filter(
        definition=definition,
        status=WorkflowVersion.Status.ACTIVE,
    ).exclude(pk=version.pk).first()
    if active_version:
        active_version.status = WorkflowVersion.Status.RETIRED
        active_version.save(update_fields=("status",))

    version.status = WorkflowVersion.Status.ACTIVE
    version.activated_by = actor
    version.activated_at = timezone.now()
    version.save(update_fields=("status", "activated_by", "activated_at"))
    if not WorkflowDefinition.objects.filter(
        association=definition.association,
        direction=definition.direction,
        is_default=True,
    ).exists():
        definition.is_default = True
        definition.save(update_fields=("is_default", "updated_at"))
    return version


@transaction.atomic
def set_workflow_default(*, definition_id, actor):
    """Select the default workflow for an association + letter direction."""
    definition = WorkflowDefinition.objects.select_for_update().select_related("association").get(
        pk=definition_id
    )
    require_workflow_manager(user=actor, association=definition.association)
    if not definition.is_enabled:
        raise ValidationError("ابتدا گردش کار را فعال کنید.")
    if not definition.versions.filter(status=WorkflowVersion.Status.ACTIVE).exists():
        raise ValidationError("فقط گردش کار دارای نسخه منتشرشده می‌تواند پیش‌فرض شود.")

    WorkflowDefinition.objects.filter(
        association=definition.association,
        direction=definition.direction,
        is_default=True,
    ).exclude(pk=definition.pk).update(is_default=False)
    if not definition.is_default:
        definition.is_default = True
        definition.save(update_fields=("is_default", "updated_at"))
    return definition


@transaction.atomic
def set_workflow_enabled(*, definition_id, enabled, actor):
    definition = WorkflowDefinition.objects.select_for_update().select_related("association").get(
        pk=definition_id
    )
    require_workflow_manager(user=actor, association=definition.association)
    enabled = bool(enabled)
    if enabled and not definition.versions.filter(status=WorkflowVersion.Status.ACTIVE).exists():
        raise ValidationError("برای فعال‌کردن گردش کار، ابتدا یک نسخه را منتشر کنید.")
    if enabled and not definition.association.is_active:
        raise ValidationError("گردش کار متعلق به کانون غیرفعال قابل فعال‌سازی نیست.")
    definition.is_enabled = enabled
    update_fields = ["is_enabled", "updated_at"]
    if not enabled and definition.is_default:
        # A disabled workflow cannot remain the default; free the default slot
        # so an already-published alternative can be selected immediately.
        definition.is_default = False
        update_fields.append("is_default")
    definition.save(update_fields=tuple(update_fields))
    return definition


def _stage_due_at(stage, *, now=None):
    """Calculate a stage deadline independently of the legacy Delivery model."""
    if stage is None or not stage.due_days:
        return None
    return (now or timezone.now()) + timedelta(days=stage.due_days)


@transaction.atomic
def start_letter_workflow_if_configured(*, letter, actor, workflow_key=None, delivery=None):
    """Bind a newly registered letter to the exact active workflow version.

    This function intentionally does not reroute deliveries yet. It captures
    the version and first stage so the next step can enforce configured stage
    transitions without changing the history of already registered letters.
    """
    if WorkflowRun.objects.filter(letter_id=letter.pk).exists():
        return WorkflowRun.objects.get(letter_id=letter.pk)

    candidates = WorkflowVersion.objects.select_for_update().filter(
        definition__association_id=letter.association_id,
        definition__direction=letter.direction,
        definition__is_enabled=True,
        definition__association__is_active=True,
        status=WorkflowVersion.Status.ACTIVE,
    ).select_related("definition")

    # A caller may explicitly select a secondary workflow by its stable key.
    # Existing integrations without a key use the marked default; for legacy
    # installations with exactly one workflow, that sole candidate is safe.
    if workflow_key:
        candidates = candidates.filter(definition__selection_key=workflow_key)
    else:
        default_candidate = candidates.filter(definition__is_default=True).first()
        if default_candidate is not None:
            candidates = candidates.filter(pk=default_candidate.pk)
        else:
            candidate_ids = list(candidates.values_list("pk", flat=True)[:2])
            if len(candidate_ids) > 1:
                raise ValidationError(
                    "برای این نوع نامه چند گردش کار منتشرشده وجود دارد؛ یکی را به‌عنوان پیش‌فرض انتخاب کنید."
                )
            if not candidate_ids:
                return None
            candidates = candidates.filter(pk=candidate_ids[0])

    version = candidates.first()
    if version is None:
        return None

    first_stage = version.stages.order_by("position", "pk").first()
    if first_stage is None:
        # Published versions are validated, but keep registration safe if a
        # manually altered database contains an incomplete version.
        raise ValidationError("نسخه فعال گردش کار فاقد مرحله است؛ ابتدا تنظیمات آن را بررسی کنید.")

    run = WorkflowRun.objects.create(
        letter=letter,
        version=version,
        current_stage=first_stage,
        current_delivery=delivery,
        current_due_at=_stage_due_at(first_stage),
        status=WorkflowRun.Status.RUNNING,
        started_by=actor,
    )
    if delivery is not None:
        _route_initial_delivery_to_stage(run=run, delivery=delivery, actor=actor)
    return run


# ---------------------------------------------------------------------------
# Runtime engine: permissions, delivery transitions and immutable audit log.
# ---------------------------------------------------------------------------

ACTIVE_DELIVERY_STATUSES = (
    Delivery.Status.PENDING,
    Delivery.Status.RECEIVED,
    Delivery.Status.READ,
    Delivery.Status.IN_PROGRESS,
)


@transaction.atomic
def _active_delivery_for_run(run, *, lock=False):
    """Resolve the current delivery, including runs created before this field existed."""
    if run.current_delivery_id:
        qs = Delivery.objects
        if lock:
            qs = qs.select_for_update()
        return qs.get(pk=run.current_delivery_id, letter_id=run.letter_id)

    # A one-time, serialized backfill for V2 runs created before current_delivery existed.
    run = WorkflowRun.objects.select_for_update().select_related(
        "current_stage", "started_by", "letter__association"
    ).get(pk=run.pk)
    if run.current_delivery_id:
        return Delivery.objects.get(pk=run.current_delivery_id, letter_id=run.letter_id)

    qs = Delivery.objects.filter(
        letter_id=run.letter_id,
        status__in=ACTIVE_DELIVERY_STATUSES,
    ).order_by("-sent_at", "-pk")
    if lock:
        qs = qs.select_for_update()
    candidates = list(qs[:2])
    if len(candidates) != 1:
        if not candidates:
            return None
        raise ValidationError(
            "برای این نامه بیش از یک تحویل باز وجود دارد؛ ابتدا سوابق ارجاع را بررسی کنید."
        )
    run.current_delivery = candidates[0]
    run.save(update_fields=("current_delivery",))
    # Backfill pre-runtime V2 executions once. Before the execution engine,
    # these runs have no WorkflowActionLog rows and still point at their first stage.
    if run.current_stage_id and not run.action_logs.exists():
        _route_initial_delivery_to_stage(
            run=run, delivery=candidates[0], actor=run.started_by
        )
    return run.current_delivery


def _active_run_for_letter(letter_id):
    return (
        WorkflowRun.objects.filter(
            letter_id=letter_id,
            status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
        )
        .select_related("current_stage", "version", "letter__association", "started_by")
        .first()
    )


def get_workflow_run_for_delivery(delivery):
    """Return the active run only when this delivery is its current work item."""
    run = _active_run_for_letter(delivery.letter_id)
    if run is None:
        return None
    try:
        current = _active_delivery_for_run(run)
    except ValidationError:
        return None
    return run if current and current.pk == delivery.pk else None



def _active_membership_for_actor(*, actor, association_id, lock=False):
    if not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        return None
    queryset = StaffMembership.objects.filter(
        user=actor,
        association_id=association_id,
        status=StaffMembership.Status.ACTIVE,
        ended_at__isnull=True,
        association__is_active=True,
    ).select_related("association", "user")
    if lock:
        queryset = queryset.select_for_update()
    return queryset.first()


def _previous_actor_for_stage(run, stage, fallback_actor=None):
    previous_action = (
        WorkflowActionLog.objects.filter(workflow_run=run, to_stage=stage)
        .select_related("actor")
        .order_by("-occurred_at", "-pk")
        .first()
    )
    if previous_action:
        return previous_action.actor
    return fallback_actor or run.started_by



def actor_can_handle_workflow_stage(*, run, stage, actor, delivery=None, lock=False):
    """Check current staff assignment against a dynamic stage policy."""
    membership = _active_membership_for_actor(
        actor=actor,
        association_id=run.letter.association_id,
        lock=lock,
    )
    if membership is None:
        return False

    # A delegated employee may act on this exact child delivery, but never on
    # another delivery or another run/stage.
    if delivery is not None and WorkflowActionLog.objects.filter(
        workflow_run=run,
        created_delivery=delivery,
        action=WorkflowStage.Action.DELEGATE,
        delegated_to=membership,
        to_stage=stage,
    ).exists():
        return True

    role = stage.assignee_role
    if role in (WorkflowStage.AssigneeRole.UNIT, WorkflowStage.AssigneeRole.UNIT_STAFF,
                WorkflowStage.AssigneeRole.UNIT_MANAGER):
        assignments = UnitAssignment.objects.filter(
            membership=membership,
            unit_id=stage.target_unit_id,
            is_active=True,
            ended_at__isnull=True,
            unit__is_active=True,
            unit__association_id=run.letter.association_id,
        )
        if lock:
            assignments = assignments.select_for_update()
        if role == WorkflowStage.AssigneeRole.UNIT_MANAGER:
            manager_value = getattr(getattr(UnitAssignment, "Role", object), "UNIT_MANAGER", "unit_manager")
            assignments = assignments.filter(role=manager_value)
        elif role == WorkflowStage.AssigneeRole.UNIT_STAFF:
            manager_value = getattr(getattr(UnitAssignment, "Role", object), "UNIT_MANAGER", "unit_manager")
            # UNIT_STAFF means a current non-manager member of the selected unit.
            assignments = assignments.exclude(role=manager_value)
        return assignments.exists()

    if role == WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE:
        return membership.pk == stage.target_membership_id

    leadership_role = None
    if role == WorkflowStage.AssigneeRole.PRESIDENT:
        leadership_role = AssociationLeadershipAssignment.Role.PRESIDENT
    elif role == WorkflowStage.AssigneeRole.INTERNAL_MANAGER:
        leadership_role = AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
    if leadership_role is not None:
        leadership = active_association_leadership(actor, run.letter.association).filter(
            role=leadership_role,
            membership_id=membership.pk,
        )
        if lock:
            leadership = leadership.select_for_update()
        return leadership.exists()

    if role == WorkflowStage.AssigneeRole.PREVIOUS_ACTOR:
        return _previous_actor_for_stage(run, stage).pk == actor.pk
    return False


def can_user_act_on_workflow_delivery(*, delivery, actor):
    """None means no active workflow; bool denies stale deliveries closed by a live run."""
    run = _active_run_for_letter(delivery.letter_id)
    if run is None:
        return None
    if run.current_stage_id is None:
        return False
    try:
        current = _active_delivery_for_run(run)
    except ValidationError:
        return False  # fail closed when a legacy run has ambiguous open deliveries
    if current is None or current.pk != delivery.pk:
        return False
    return actor_can_handle_workflow_stage(
        run=run,
        stage=run.current_stage,
        actor=actor,
        delivery=delivery,
    )


def is_workflow_controlled_delivery(delivery):
    # Parent/stale deliveries remain controlled while any active run exists
    # for the same letter; legacy endpoints must never bypass the current stage.
    return _active_run_for_letter(delivery.letter_id) is not None



def workflow_delivery_ids_for_user(user):
    """
    فقط ارجاع جاری‌ای را برمی‌گرداند که کاربر هم مسئول مرحله آن باشد
    و هم مجوز مشاهده محتوای نامه را داشته باشد.
    """
    if user is None or not getattr(user, "is_active", False):
        return []

    from .confidentiality import can_view_confidential_delivery_content

    runs = (
        WorkflowRun.objects.filter(
            status__in=(
                WorkflowRun.Status.RUNNING,
                WorkflowRun.Status.ON_HOLD,
            ),
            current_stage__isnull=False,
        )
        .select_related(
            "current_stage__target_unit",
            "current_stage__target_membership__user",
            "letter__association",
            "started_by",
        )
        .order_by("pk")
    )

    delivery_ids = []

    for run in runs.iterator():
        try:
            delivery = _active_delivery_for_run(run)
        except ValidationError:
            continue

        if delivery is None:
            continue

        if not actor_can_handle_workflow_stage(
            run=run,
            stage=run.current_stage,
            actor=user,
            delivery=delivery,
        ):
            continue

        if not can_view_confidential_delivery_content(
            actor=user,
            delivery=delivery,
        ):
            continue

        delivery_ids.append(delivery.pk)

    return delivery_ids
def _resolve_stage_recipient(*, run, stage, previous_actor=None):
    """Resolve current unit/user using current association records, not constants."""
    unit_roles = (
        WorkflowStage.AssigneeRole.UNIT,
        WorkflowStage.AssigneeRole.UNIT_MANAGER,
        WorkflowStage.AssigneeRole.UNIT_STAFF,
    )
    if stage.assignee_role in unit_roles:
        unit = stage.target_unit
        if not unit or not unit.is_active or unit.association_id != run.letter.association_id:
            raise ValidationError("واحد مسئول این مرحله دیگر فعال یا متعلق به کانون نامه نیست.")
        return unit, None

    if stage.assignee_role == WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE:
        membership = StaffMembership.objects.select_for_update().select_related("user").get(
            pk=stage.target_membership_id,
        )
    elif stage.assignee_role in (
        WorkflowStage.AssigneeRole.PRESIDENT,
        WorkflowStage.AssigneeRole.INTERNAL_MANAGER,
    ):
        role = (
            AssociationLeadershipAssignment.Role.PRESIDENT
            if stage.assignee_role == WorkflowStage.AssigneeRole.PRESIDENT
            else AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
        )
        assignment = (
            AssociationLeadershipAssignment.objects.select_for_update().filter(
                association_id=run.letter.association_id,
                role=role,
                ended_at__isnull=True,
                started_at__lte=timezone.localdate(),
                membership__status=StaffMembership.Status.ACTIVE,
                membership__ended_at__isnull=True,
                membership__user__is_active=True,
            )
            .select_related("membership__user")
            .order_by("-started_at", "-pk")
            .first()
        )
        membership = assignment.membership if assignment else None
    elif stage.assignee_role == WorkflowStage.AssigneeRole.PREVIOUS_ACTOR:
        previous_actor_user = _previous_actor_for_stage(run, stage, fallback_actor=previous_actor)
        membership = StaffMembership.objects.select_for_update().filter(
            user=previous_actor_user,
            association_id=run.letter.association_id,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            user__is_active=True,
        ).first()
    else:
        membership = None

    if membership is None or membership.association_id != run.letter.association_id:
        raise ValidationError("برای مرحله بعد، مسئول فعال و معتبری در ساختار کانون پیدا نشد.")
    if membership.status != StaffMembership.Status.ACTIVE or membership.ended_at is not None or not membership.user.is_active:
        raise ValidationError("مسئول تعیین‌شده برای مرحله بعد همکاری فعال ندارد.")
    return None, membership.user


def _route_initial_delivery_to_stage(*, run, delivery, actor):
    """Keep the registration delivery when it matches stage one; otherwise route it once."""
    if run.current_due_at is None and run.current_stage and run.current_stage.due_days:
        run.current_due_at = _stage_due_at(run.current_stage)
        run.save(update_fields=("current_due_at",))
    recipient_unit, recipient_user = _resolve_stage_recipient(
        run=run, stage=run.current_stage, previous_actor=actor
    )
    if (
        delivery.recipient_unit_id == (recipient_unit.pk if recipient_unit else None)
        and delivery.recipient_user_id == (recipient_user.pk if recipient_user else None)
    ):
        return delivery

    now = timezone.now()
    child = Delivery(
        letter=delivery.letter,
        parent_delivery=delivery,
        recipient_unit=recipient_unit,
        recipient_user=recipient_user,
        assigned_by=actor,
        internal_note=run.current_stage.instructions or f"ورود به مرحله: {run.current_stage.name}",
    )
    child.full_clean()
    child.save()
    delivery.status = Delivery.Status.FORWARDED
    delivery.completed_at = now
    delivery.save(update_fields=("status", "completed_at"))
    run.current_delivery = child
    run.save(update_fields=("current_delivery", "current_due_at"))
    metadata = {
        "workflow_run_id": run.pk,
        "workflow_version_id": run.version_id,
        "to_stage_id": run.current_stage_id,
        "to_position": run.current_stage.position,
        "initial_stage_routing": True,
    }
    DeliveryEvent.objects.create(
        delivery=delivery,
        event_type=DeliveryEvent.Type.FORWARDED,
        actor=actor,
        description=f"ارجاع از ثبت دبیرخانه به مرحله «{run.current_stage.name}»",
        metadata=metadata,
    )
    DeliveryEvent.objects.create(
        delivery=child,
        event_type=DeliveryEvent.Type.CREATED,
        actor=actor,
        description=f"شروع مرحله «{run.current_stage.name}»",
        metadata=metadata,
    )
    return child


def _workflow_event(*, delivery, event_type, actor, description, metadata):
    DeliveryEvent.objects.create(
        delivery=delivery,
        event_type=event_type,
        actor=actor,
        description=(description or "")[:4000],
        metadata=metadata or {},
    )


@transaction.atomic
def perform_workflow_action(
    *, delivery_id, actor, action, description="", delegated_membership_id=None,
    ip_address=None, user_agent="",
):
    """Apply one configured workflow action under row locks and append-only audit."""
    # Lock by letter/run first, then the current delivery. Every transition for
    # a letter serializes on the WorkflowRun row, preventing double approval.
    delivery_hint = Delivery.objects.select_related("letter").get(pk=delivery_id)
    run = (
        WorkflowRun.objects.select_for_update(of = ("self",))
        .select_related("version", "letter__association", "started_by")
        .get(letter_id = delivery_hint.letter_id)
    )
    if run.status not in (WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD):
        raise ValidationError("گردش کار این نامه قبلاً پایان یافته است.")

    current_delivery = _active_delivery_for_run(run, lock=True)
    if current_delivery is None or current_delivery.pk != delivery_id:
        raise ValidationError("این ارجاع دیگر مرحله جاری گردش کار نیست؛ صفحه را تازه‌سازی کنید.")
    current_delivery = Delivery.objects.select_for_update(of=("self",)).select_related(
        "letter", "recipient_unit", "parent_delivery"
    ).get(pk=delivery_id)
    stage = WorkflowStage.objects.select_for_update(of = ("self",)).select_related(
        "target_unit", "target_membership__user", "version__definition__association"
    ).get(pk = run.current_stage_id)

    if action not in WorkflowStage.Action.values:
        raise ValidationError("اقدام درخواستی معتبر نیست.")
    if run.status == WorkflowRun.Status.ON_HOLD and action not in (
        WorkflowStage.Action.RESUME, WorkflowStage.Action.COMMENT,
    ):
        raise ValidationError("گردش کار متوقف است؛ ابتدا آن را ادامه دهید.")
    if run.status == WorkflowRun.Status.RUNNING and action == WorkflowStage.Action.RESUME:
        raise ValidationError("این گردش کار در وضعیت توقف نیست.")
    if action != WorkflowStage.Action.RESUME:
        hold_comment = run.status == WorkflowRun.Status.ON_HOLD and action == WorkflowStage.Action.COMMENT
        if not hold_comment and action not in (stage.allowed_actions or []):
            raise PermissionDenied("این اقدام در مرحله جاری مجاز نیست.")
    if not actor_can_handle_workflow_stage(
        run=run, stage=stage, actor=actor, delivery=current_delivery, lock=True
    ):
        raise PermissionDenied("شما مسئول مجاز مرحله جاری این گردش کار نیستید.")
    from .confidentiality import can_view_confidential_delivery_content

    if not can_view_confidential_delivery_content(
            actor = actor,
            delivery = current_delivery,
    ) :
        raise PermissionDenied(
            "شما مجاز به مشاهده یا اقدام روی محتوای این نامه محرمانه نیستید."
        )

    now = timezone.now()
    note = (description or "").strip()
    if action in (
        WorkflowStage.Action.REJECT,
        WorkflowStage.Action.RETURN,
        WorkflowStage.Action.REQUEST_CHANGES,
        WorkflowStage.Action.HOLD,
        WorkflowStage.Action.COMMENT,
    ) and not note:
        raise ValidationError("برای رد، بازگشت، درخواست اصلاح، توقف یا ثبت نظر، درج توضیح الزامی است.")
    metadata = {
        "workflow_run_id": run.pk,
        "workflow_version_id": run.version_id,
        "from_stage_id": stage.pk,
        "from_position": stage.position,
        "action": action,
        "ip_address": ip_address,
        "user_agent": (user_agent or "")[:500],
    }
    next_stage = None
    created_delivery = None
    delegated_membership = None

    if action == WorkflowStage.Action.DELEGATE:
        if not stage.target_unit_id:
            raise ValidationError("واگذاری فقط برای مرحله دارای واحد مسئول امکان‌پذیر است.")
        try:
            delegated_membership = StaffMembership.objects.select_for_update().select_related(
                "user", "association"
            ).get(
                pk=delegated_membership_id,
                association_id=run.letter.association_id,
                status=StaffMembership.Status.ACTIVE,
                ended_at__isnull=True,
                user__is_active=True,
                assignments__unit_id=stage.target_unit_id,
                assignments__is_active=True,
                assignments__ended_at__isnull=True,
            )
        except (StaffMembership.DoesNotExist, TypeError, ValueError):
            raise ValidationError("کارمند انتخاب‌شده عضو فعال واحد مسئول این مرحله نیست.")
        recipient_unit, recipient_user = None, delegated_membership.user
        created_delivery = Delivery(
            letter=current_delivery.letter,
            parent_delivery=current_delivery,
            recipient_user=recipient_user,
            assigned_by=actor,
            internal_note=note or f"واگذاری مرحله: {stage.name}",
        )
        created_delivery.full_clean()
        created_delivery.save()
        current_delivery.status = Delivery.Status.FORWARDED
        current_delivery.completed_at = now
        current_delivery.save(update_fields=("status", "completed_at"))
        metadata.update({"to_stage_id": stage.pk, "delegated_membership_id": delegated_membership.pk})
        run.current_delivery = created_delivery
        run.save(update_fields=("current_delivery",))
        _workflow_event(
            delivery=current_delivery,
            event_type=DeliveryEvent.Type.FORWARDED,
            actor=actor,
            description=note or "ارجاع کار به کارمند دیگر در همان مرحله",
            metadata=metadata,
        )
        _workflow_event(
            delivery=created_delivery,
            event_type=DeliveryEvent.Type.CREATED,
            actor=actor,
            description=f"واگذاری از مرحله «{stage.name}»",
            metadata=metadata,
        )

    elif action == WorkflowStage.Action.COMMENT:
        _workflow_event(
            delivery=current_delivery, event_type=DeliveryEvent.Type.NOTE_ADDED,
            actor=actor, description=note, metadata=metadata,
        )

    elif action == WorkflowStage.Action.HOLD:
        run.status = WorkflowRun.Status.ON_HOLD
        run.save(update_fields=("status",))
        _workflow_event(
            delivery=current_delivery, event_type=DeliveryEvent.Type.NOTE_ADDED,
            actor=actor, description=note or "گردش کار متوقف شد و در انتظار پاسخ است.", metadata=metadata,
        )

    elif action == WorkflowStage.Action.RESUME:
        run.status = WorkflowRun.Status.RUNNING
        run.save(update_fields=("status",))
        _workflow_event(
            delivery=current_delivery, event_type=DeliveryEvent.Type.NOTE_ADDED,
            actor=actor, description=note or "گردش کار ادامه یافت.", metadata=metadata,
        )

    elif action == WorkflowStage.Action.REJECT:
        current_delivery.status = Delivery.Status.RETURNED
        current_delivery.completed_at = now
        current_delivery.save(update_fields=("status", "completed_at"))
        run.status = WorkflowRun.Status.REJECTED
        run.completed_at = now
        run.current_due_at = None
        run.save(update_fields=("status", "completed_at", "current_due_at"))
        _workflow_event(
            delivery=current_delivery, event_type=DeliveryEvent.Type.RETURNED,
            actor=actor, description=note or "درخواست در مرحله جاری رد شد.", metadata=metadata,
        )

    elif action in (WorkflowStage.Action.APPROVE, WorkflowStage.Action.REFER):
        next_stage = run.version.stages.filter(position__gt=stage.position).order_by("position", "pk").first()
        if next_stage is None:
            current_delivery.status = Delivery.Status.COMPLETED
            current_delivery.completed_at = now
            current_delivery.save(update_fields=("status", "completed_at"))
            run.status = WorkflowRun.Status.COMPLETED
            run.completed_at = now
            run.current_due_at = None
            run.save(update_fields=("status", "completed_at", "current_due_at"))
            _workflow_event(
                delivery=current_delivery, event_type=DeliveryEvent.Type.COMPLETED,
                actor=actor, description=note or "آخرین مرحله گردش کار تأیید و تکمیل شد.", metadata=metadata,
            )
        else:
            recipient_unit, recipient_user = _resolve_stage_recipient(run=run, stage=next_stage, previous_actor=actor)
            created_delivery = Delivery(
                letter=current_delivery.letter,
                parent_delivery=current_delivery,
                recipient_unit=recipient_unit,
                recipient_user=recipient_user,
                assigned_by=actor,
                internal_note=note or next_stage.instructions or f"ارجاع به مرحله: {next_stage.name}",
            )
            created_delivery.full_clean()
            created_delivery.save()
            current_delivery.status = Delivery.Status.FORWARDED
            current_delivery.completed_at = now
            current_delivery.save(update_fields=("status", "completed_at"))
            metadata.update({"to_stage_id": next_stage.pk, "to_position": next_stage.position})
            run.current_stage = next_stage
            run.current_delivery = created_delivery
            run.current_due_at = _stage_due_at(next_stage, now=now)
            run.save(update_fields=("current_stage", "current_delivery", "current_due_at"))
            _workflow_event(
                delivery=current_delivery, event_type=DeliveryEvent.Type.FORWARDED,
                actor=actor, description=note or f"تأیید و ارجاع به مرحله «{next_stage.name}»", metadata=metadata,
            )
            _workflow_event(
                delivery=created_delivery, event_type=DeliveryEvent.Type.CREATED,
                actor=actor, description=f"ورود نامه به مرحله «{next_stage.name}»", metadata=metadata,
            )

    elif action in (WorkflowStage.Action.RETURN, WorkflowStage.Action.REQUEST_CHANGES):
        previous_stage = run.version.stages.filter(position__lt=stage.position).order_by("-position", "-pk").first()
        if previous_stage is None:
            raise ValidationError("مرحله قبلی وجود ندارد؛ برای بازگشت باید حداقل دو مرحله تعریف شده باشد.")
        recipient_unit, recipient_user = _resolve_stage_recipient(run=run, stage=previous_stage, previous_actor=actor)
        created_delivery = Delivery(
            letter=current_delivery.letter,
            parent_delivery=current_delivery,
            recipient_unit=recipient_unit,
            recipient_user=recipient_user,
            assigned_by=actor,
            internal_note=note or f"بازگشت به مرحله: {previous_stage.name}",
        )
        created_delivery.full_clean()
        created_delivery.save()
        current_delivery.status = Delivery.Status.RETURNED
        current_delivery.completed_at = now
        current_delivery.save(update_fields=("status", "completed_at"))
        metadata.update({"to_stage_id": previous_stage.pk, "to_position": previous_stage.position})
        run.current_stage = previous_stage
        run.current_delivery = created_delivery
        run.current_due_at = _stage_due_at(previous_stage, now=now)
        run.save(update_fields=("current_stage", "current_delivery", "current_due_at"))
        _workflow_event(
            delivery=current_delivery, event_type=DeliveryEvent.Type.RETURNED,
            actor=actor, description=note or f"بازگشت به مرحله «{previous_stage.name}»", metadata=metadata,
        )
        _workflow_event(
            delivery=created_delivery, event_type=DeliveryEvent.Type.CREATED,
            actor=actor, description=f"بازگشت نامه به مرحله «{previous_stage.name}»", metadata=metadata,
        )

    else:
        raise ValidationError("این اقدام هنوز در موتور اجرایی پیاده‌سازی نشده است.")

    WorkflowActionLog.objects.create(
        workflow_run=run,
        delivery=current_delivery,
        created_delivery=created_delivery,
        actor=actor,
        action=action,
        from_stage=stage,
        to_stage=next_stage if next_stage is not None else (stage if action in (
            WorkflowStage.Action.COMMENT, WorkflowStage.Action.HOLD,
            WorkflowStage.Action.RESUME, WorkflowStage.Action.DELEGATE,
        ) else None),
        delegated_to=delegated_membership,
        description=note,
        metadata=metadata,
    )
    return run, created_delivery or current_delivery
