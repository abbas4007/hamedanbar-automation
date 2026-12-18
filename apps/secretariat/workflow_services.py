"""Business rules for configuring and publishing versioned workflows."""

# HMB_SECRETARIAT_PRESIDENT_SELECTIVE_REVIEW_V2_NONDEFAULT_FIX
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from datetime import timedelta

from django.db.models import Exists, F, Max, OuterRef, Q, Subquery
from django.utils import timezone

from apps.organizations.leadership_permissions import active_association_leadership
from apps.organizations.leadership_models import AssociationLeadershipAssignment
from apps.organizations.appointment_models import (
    MemberAssociationMembership, OrganizationalAppointment, OrganizationalPosition,
)
from apps.organizations.models import Association, OrganizationalUnit, StaffMembership, UnitAssignment
from apps.organizations.appointment_permissions import (
    active_unit_appointment_ids,
    has_active_unit_appointment,
)

from .workflow_models import (
    WorkflowActionLog, WorkflowDefinition, WorkflowStage, WorkflowVersion, WorkflowRun,
)
from .models import Delivery, DeliveryEvent, Letter

WORKFLOW_LEADERSHIP_CODES = (
    WorkflowStage.AssigneeRole.PRESIDENT,
    WorkflowStage.AssigneeRole.INTERNAL_MANAGER,
)

# The same two association-level positions manage workflow definitions.
MANAGEMENT_ROLES = (
    AssociationLeadershipAssignment.Role.PRESIDENT,
    AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
)


def _active_workflow_appointments(*, user=None, association_id=None, role_codes=None, lock=False):
    """Return valid current association-level appointments for workflow roles.

    The new appointment model is authoritative whenever it has any history for
    an association/role. Legacy leadership assignments are only a compatibility
    fallback for associations that have not yet migrated that role.
    """
    today = timezone.localdate()
    queryset = OrganizationalAppointment.objects.filter(
        association__is_active=True,
        unit__isnull=True,
        ended_at__isnull=True,
        started_at__lte=today,
        position__is_active=True,
        position__scope=OrganizationalPosition.Scope.ASSOCIATION,
        position__code__in=(role_codes or WORKFLOW_LEADERSHIP_CODES),
    ).select_related(
        "association",
        "position",
        "staff_membership__user",
        "staff_membership__association",
        "member_association_membership__member_profile__user",
        "member_association_membership__association",
    )
    if association_id is not None:
        queryset = queryset.filter(association_id=association_id)
    if user is not None:
        queryset = queryset.filter(
            Q(staff_membership__user_id=user.pk)
            | Q(member_association_membership__member_profile__user_id=user.pk)
        )
    if lock:
        if association_id is None:
            raise ValueError("association_id is required when locking workflow appointments")
        # Appointment services serialize assignment/end on the position row.
        # Lock it first so a role cannot be reassigned between authorization
        # and the action commit, including the no-current-appointment case.
        list(
            OrganizationalPosition.objects.select_for_update(of=("self",))
            .filter(
                association_id=association_id,
                scope=OrganizationalPosition.Scope.ASSOCIATION,
                code__in=(role_codes or WORKFLOW_LEADERSHIP_CODES),
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        queryset = queryset.select_for_update(of=("self",))
        locked_refs = list(
            queryset.order_by("pk").values_list(
                "pk", "staff_membership_id", "member_association_membership_id"
            )
        )
        staff_ids = [staff_id for _pk, staff_id, _member_id in locked_refs if staff_id]
        member_ids = [member_id for _pk, _staff_id, member_id in locked_refs if member_id]
        if staff_ids:
            list(
                StaffMembership.objects.select_for_update(of=("self",))
                .filter(pk__in=staff_ids).order_by("pk").values_list("pk", flat=True)
            )
        if member_ids:
            list(
                MemberAssociationMembership.objects.select_for_update(of=("self",))
                .filter(pk__in=member_ids).order_by("pk").values_list("pk", flat=True)
            )
        appointment_ids = [pk for pk, _staff_id, _member_id in locked_refs]
        queryset = OrganizationalAppointment.objects.filter(pk__in=appointment_ids).select_related(
            "association",
            "position",
            "staff_membership__user",
            "staff_membership__association",
            "member_association_membership__member_profile__user",
            "member_association_membership__association",
        )

    valid = []
    for appointment in queryset.order_by("association_id", "position__code", "-started_at", "-pk"):
        if appointment.staff_membership_id:
            membership = appointment.staff_membership
            if (
                appointment.position.allow_staff
                and membership.status == StaffMembership.Status.ACTIVE
                and membership.ended_at is None
                and membership.user.is_active
            ):
                valid.append(appointment)
        elif appointment.member_association_membership_id:
            membership = appointment.member_association_membership
            profile = membership.member_profile
            allowed_types = appointment.position.eligible_member_types or []
            if (
                appointment.position.allow_members
                and membership.is_eligible_for_appointment
                and (not allowed_types or profile.member_type in allowed_types)
                and profile.user.is_active
            ):
                valid.append(appointment)
    return valid


def _appointment_history_pairs(*, association_ids=None):
    queryset = OrganizationalAppointment.objects.filter(
        position__code__in=WORKFLOW_LEADERSHIP_CODES,
    )
    if association_ids is not None:
        queryset = queryset.filter(association_id__in=association_ids)
    return set(queryset.values_list("association_id", "position__code"))


def _active_workflow_leadership_pairs_for_user(user):
    appointments = _active_workflow_appointments(user=user)
    pairs = {
        (appointment.association_id, appointment.position.code)
        for appointment in appointments
    }
    legacy_pairs = list(
        active_association_leadership(user).values_list("association_id", "role")
    )
    history_pairs = _appointment_history_pairs(
        association_ids={association_id for association_id, _ in pairs}
        | {association_id for association_id, _ in legacy_pairs}
    )
    # Preserve the old model only where the new model has no history for that
    # specific association/role. An ended new appointment must not resurrect
    # its copied legacy counterpart.
    for association_id, role in legacy_pairs:
        if (association_id, role) not in history_pairs:
            pairs.add((association_id, role))
    return pairs


def workflow_leadership_association_ids(user, role_codes=None):
    """Return active association IDs for current organizational leadership roles.

    This is the shared source of truth for both member-presidents and legacy
    staff leadership assignments. Membership in a professional-member group
    never removes a separately appointed association role.
    """
    if user is None or not getattr(user, "is_active", False):
        return set()
    allowed_codes = set(role_codes or WORKFLOW_LEADERSHIP_CODES)
    return {
        association_id
        for association_id, role_code in _active_workflow_leadership_pairs_for_user(user)
        if role_code in allowed_codes
    }


def has_workflow_leadership_role(user, association_id=None, role_codes=None):
    if user is None or not getattr(user, "is_active", False):
        return False
    pairs = _active_workflow_leadership_pairs_for_user(user)
    allowed_codes = set(role_codes or WORKFLOW_LEADERSHIP_CODES)
    return any(
        code in allowed_codes and (association_id is None or assoc_id == association_id)
        for assoc_id, code in pairs
    )


def is_online_request_owner(*, actor, letter_id):
    """Whether actor submitted the online request that produced this letter."""
    if actor is None or not getattr(actor, "pk", None):
        return False
    from .online_request_models import OnlineRequest
    return OnlineRequest.objects.filter(
        registered_letter_id=letter_id,
        member_profile__user_id=actor.pk,
    ).exists()


def delegated_membership_for_delivery(*, actor, run, delivery, lock=False):
    """Return the active employee explicitly delegated this exact live delivery."""
    if (
        actor is None
        or not getattr(actor, "is_active", False)
        or delivery is None
        or delivery.recipient_user_id != getattr(actor, "pk", None)
    ):
        return None
    membership = _active_membership_for_actor(
        actor=actor,
        association_id=run.letter.association_id,
        lock=lock,
    )
    if membership is None:
        return None
    logs = WorkflowActionLog.objects.filter(
        workflow_run=run,
        created_delivery=delivery,
        action=WorkflowStage.Action.DELEGATE,
        delegated_to=membership,
        to_stage=run.current_stage,
    ).order_by("-occurred_at", "-pk")
    if lock:
        logs = logs.select_for_update(of=("self",))
    delegation_log = logs.first()
    if delegation_log is None:
        return None
    unit_id = (delegation_log.metadata or {}).get("delegation_unit_id")
    if not unit_id:
        return None
    assignments = UnitAssignment.objects.filter(
        membership=membership,
        unit_id=unit_id,
        is_active=True,
        ended_at__isnull=True,
        unit__is_active=True,
        unit__association_id=run.letter.association_id,
    )
    if lock:
        assignments = assignments.select_for_update(of=("self",))
    if assignments.first() is None:
        return None
    return membership


def _has_appointment_history(*, association_id, role_code):
    return OrganizationalAppointment.objects.filter(
        association_id=association_id,
        position__code=role_code,
    ).exists()


def _active_appointment_user(*, association_id, role_code, lock=False):
    appointments = _active_workflow_appointments(
        association_id=association_id,
        role_codes=(role_code,),
        lock=lock,
    )
    if len(appointments) > 1:
        raise ValidationError("برای این سمت بیش از یک انتصاب فعال وجود دارد؛ ابتدا ساختار سازمانی را اصلاح کنید.")
    if appointments:
        return appointments[0].user
    if _has_appointment_history(association_id=association_id, role_code=role_code):
        raise ValidationError("برای این مرحله، انتصاب فعال و معتبری در ساختار سازمانی وجود ندارد.")
    return None


def manageable_associations(user):
    """Associations the caller may administer workflows for."""
    if user is None or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return Association.objects.none()
    if getattr(user, "is_superuser", False):
        return Association.objects.filter(is_active=True).order_by("name")

    association_ids = {
        association_id
        for association_id, role_code in _active_workflow_leadership_pairs_for_user(user)
        if role_code in MANAGEMENT_ROLES
    }
    return Association.objects.filter(is_active=True, pk__in=association_ids).order_by("name")


def require_workflow_manager(*, user, association):
    if user is None or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied("برای مدیریت گردش کار باید وارد سامانه شوید.")
    if getattr(user, "is_superuser", False):
        return True
    if not has_workflow_leadership_role(
        user,
        association_id=association.pk,
        role_codes=MANAGEMENT_ROLES,
    ):
        raise PermissionDenied("فقط رئیس کانون یا مدیر داخلی مجاز به تنظیم گردش کار این کانون است.")
    return True


def _get_locked_workflow_definition(*, definition_id):
    """Lock workflow configuration in the global Association -> Definition order."""
    association_id = WorkflowDefinition.objects.only("association_id").get(
        pk=definition_id
    ).association_id
    Association.objects.select_for_update().get(pk=association_id)
    return (
        WorkflowDefinition.objects.select_for_update(of=("self",))
        .select_related("association")
        .get(pk=definition_id)
    )


@transaction.atomic
def create_workflow_definition(*, association_id, direction, name, actor, selection_key=None, make_default=True):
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
    if make_default and has_sibling and not siblings.filter(is_default=True).exists():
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
            is_default=bool(make_default and not has_sibling),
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
    definition = _get_locked_workflow_definition(definition_id=definition_id)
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

    for stage in source.stages.select_related("target_unit", "delegation_unit", "target_membership").order_by("position", "pk"):
        WorkflowStage.objects.create(
            version=draft,
            position=stage.position,
            name=stage.name,
            assignee_role=stage.assignee_role,
            target_unit=stage.target_unit,
            target_membership=stage.target_membership,
            delegation_unit=stage.delegation_unit,
            due_days=stage.due_days,
            allowed_actions=list(stage.allowed_actions or []),
            instructions=stage.instructions,
        )
    return draft


@transaction.atomic
def publish_workflow_version(*, definition_id, version_id, actor, make_default_if_missing=True):
    definition = _get_locked_workflow_definition(definition_id=definition_id)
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
        .select_related("target_unit", "delegation_unit")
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

    active_version = WorkflowVersion.objects.select_for_update(of=("self",)).filter(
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
    if make_default_if_missing and not WorkflowDefinition.objects.filter(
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
    definition = _get_locked_workflow_definition(definition_id=definition_id)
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
    definition = _get_locked_workflow_definition(definition_id=definition_id)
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
    """Bind a letter to one published workflow and route its initial delivery.

    Locking Association then Letter serializes workflow creation against draft,
    registration and legacy delivery mutations. It also prevents lock inversion
    with organizational appointment and registry services.
    """
    association_id = Letter.objects.only("association_id").get(pk=letter.pk).association_id
    Association.objects.select_for_update().get(pk=association_id)
    letter = Letter.objects.select_for_update(of=("self",)).select_related(
        "association"
    ).get(pk=letter.pk)
    if letter.status != Letter.Status.REGISTERED:
        raise ValidationError("فقط نامه ثبت‌شده و فعال می‌تواند وارد گردش کار شود.")
    existing_run = WorkflowRun.objects.select_for_update(of=("self",)).filter(
        letter_id=letter.pk
    ).first()
    if existing_run is not None:
        return existing_run

    candidates = WorkflowVersion.objects.select_for_update(of=("self",)).filter(
        definition__association_id=letter.association_id,
        definition__direction=letter.direction,
        definition__is_enabled=True,
        definition__association__is_active=True,
        status=WorkflowVersion.Status.ACTIVE,
    ).select_related("definition")

    # A caller may explicitly select a non-default workflow by stable key.
    # Ordinary registration uses the marked default. Only unkeyed legacy
    # workflows may be used as an implicit sole-candidate fallback; a keyed
    # workflow is intentionally opt-in and must never capture every incoming
    # letter merely because it is currently the only published definition.
    if workflow_key:
        candidates = candidates.filter(definition__selection_key=workflow_key)
    else:
        default_candidate = candidates.filter(definition__is_default=True).first()
        if default_candidate is not None:
            candidates = candidates.filter(pk=default_candidate.pk)
        else:
            legacy_candidates = candidates.filter(definition__selection_key__isnull=True)
            candidate_ids = list(legacy_candidates.values_list("pk", flat=True)[:2])
            if len(candidate_ids) > 1:
                raise ValidationError(
                    "برای این نوع نامه چند گردش کار منتشرشده وجود دارد؛ یکی را به‌عنوان پیش‌فرض انتخاب کنید."
                )
            if not candidate_ids:
                return None
            candidates = legacy_candidates.filter(pk=candidate_ids[0])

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
def _active_delivery_for_run(run, *, lock=False, backfill=True):
    """Resolve the active delivery.

    ``backfill=False`` is for read paths: legacy runs with no current_delivery
    are resolved only when they have exactly one open delivery, without writing
    or changing workflow state during a GET request. Mutating paths may use the
    default backfill behavior while holding the WorkflowRun lock.
    """
    if run.current_delivery_id:
        if not lock and "current_delivery" in run._state.fields_cache:
            cached = run._state.fields_cache["current_delivery"]
            if cached is not None and cached.letter_id == run.letter_id:
                if cached.status not in ACTIVE_DELIVERY_STATUSES:
                    raise ValidationError(
                        "ارجاع جاری گردش کار در وضعیت فعال نیست؛ ابتدا سوابق ناسازگار را بررسی کنید."
                    )
                return cached
        # Load the relations consumed by runtime actions in the same query.
        # Some are nullable, so PostgreSQL must lock only the Delivery root.
        qs = Delivery.objects.select_related(
            "letter",
            "recipient_unit",
            "parent_delivery",
        )
        if lock:
            qs = qs.select_for_update(of=("self",))
        delivery = qs.get(pk=run.current_delivery_id, letter_id=run.letter_id)
        if delivery.status not in ACTIVE_DELIVERY_STATUSES:
            raise ValidationError(
                "ارجاع جاری گردش کار در وضعیت فعال نیست؛ ابتدا سوابق ناسازگار را بررسی کنید."
            )
        return delivery

    if not backfill:
        candidates = list(
            Delivery.objects.filter(
                letter_id=run.letter_id,
                status__in=ACTIVE_DELIVERY_STATUSES,
            )
            .select_related("letter", "recipient_unit", "recipient_user")
            .order_by("-sent_at", "-pk")[:2]
        )
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            return None
        raise ValidationError(
            "برای این نامه بیش از یک تحویل باز وجود دارد؛ ابتدا سوابق ارجاع را بررسی کنید."
        )

    # Serialize one-time backfill. Only WorkflowRun itself is locked; the
    # nullable current_stage/start-user joins are loaded but not locked.
    run = WorkflowRun.objects.select_for_update(of=("self",)).select_related(
        "current_stage", "started_by", "letter__association"
    ).get(pk=run.pk)
    if run.current_delivery_id:
        qs = Delivery.objects
        if lock:
            qs = qs.select_for_update(of=("self",))
        return qs.get(pk=run.current_delivery_id, letter_id=run.letter_id)

    qs = Delivery.objects.filter(
        letter_id=run.letter_id,
        status__in=ACTIVE_DELIVERY_STATUSES,
    ).order_by("-sent_at", "-pk")
    if lock:
        qs = qs.select_for_update(of=("self",))
    candidates = list(qs[:2])
    if len(candidates) != 1:
        if not candidates:
            return None
        raise ValidationError(
            "برای این نامه بیش از یک تحویل باز وجود دارد؛ ابتدا سوابق ارجاع را بررسی کنید."
        )
    run.current_delivery = candidates[0]
    run.save(update_fields=("current_delivery",))
    # Pre-runtime runs can be routed once into their configured first stage.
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
        current = _active_delivery_for_run(run, backfill=False)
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
        queryset = queryset.select_for_update(of=("self",))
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
    """Check current assignment against the stage policy and active organization records."""
    if not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        return False

    role = stage.assignee_role
    # A delegated employee may act only on the exact child delivery created
    # for them; this check must precede the association-level role check.
    if delivery is not None and delegated_membership_for_delivery(
        actor=actor, run=run, delivery=delivery, lock=lock
    ) is not None:
        return True
    if role in (WorkflowStage.AssigneeRole.PRESIDENT, WorkflowStage.AssigneeRole.INTERNAL_MANAGER):
        role_code = (
            WorkflowStage.AssigneeRole.PRESIDENT
            if role == WorkflowStage.AssigneeRole.PRESIDENT
            else WorkflowStage.AssigneeRole.INTERNAL_MANAGER
        )
        appointments = _active_workflow_appointments(
            user=actor,
            association_id=run.letter.association_id,
            role_codes=(role_code,),
            lock=lock,
        )
        if appointments:
            return True
        if _has_appointment_history(
            association_id=run.letter.association_id,
            role_code=role_code,
        ):
            return False
        legacy_role = (
            AssociationLeadershipAssignment.Role.PRESIDENT
            if role == WorkflowStage.AssigneeRole.PRESIDENT
            else AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
        )
        legacy_assignments = active_association_leadership(
            actor, run.letter.association
        ).filter(role=legacy_role)
        if lock:
            legacy_assignments = legacy_assignments.select_for_update(of=("self",))
        return legacy_assignments.exists()

    if role == WorkflowStage.AssigneeRole.PREVIOUS_ACTOR:
        previous_actor = _previous_actor_for_stage(run, stage)
        if previous_actor is None or previous_actor.pk != actor.pk:
            return False
        membership = _active_membership_for_actor(
            actor=actor,
            association_id=run.letter.association_id,
            lock=lock,
        )
        if membership is not None:
            return True
        member_memberships = MemberAssociationMembership.objects.filter(
            member_profile__user_id=actor.pk,
            association_id=run.letter.association_id,
            ended_at__isnull=True,
            member_profile__membership_status="active",
            member_profile__user__is_active=True,
            association__is_active=True,
        )
        if lock:
            member_memberships = member_memberships.select_for_update(of=("self",))
        return member_memberships.exists()

    membership = _active_membership_for_actor(
        actor=actor,
        association_id=run.letter.association_id,
        lock=lock,
    )
    if membership is None:
        if (
            role in (WorkflowStage.AssigneeRole.UNIT, WorkflowStage.AssigneeRole.UNIT_STAFF)
            and stage.target_unit_id
        ):
            return has_active_unit_appointment(actor, stage.target_unit)
        return False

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
            assignments = assignments.select_for_update(of=("self",))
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

    return False


def can_user_act_on_workflow_delivery(*, delivery, actor, lock=False):
    """None means no active workflow; bool denies stale deliveries closed by a live run."""
    run_queryset = WorkflowRun.objects.filter(
        letter_id=delivery.letter_id,
        status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
    ).select_related("current_stage", "version", "letter__association", "started_by")
    if lock:
        run_queryset = run_queryset.select_for_update(of=("self",))
    run = run_queryset.order_by("pk").first()
    if run is None:
        return None
    if run.current_stage_id is None:
        return False
    try:
        current = _active_delivery_for_run(run, lock=lock, backfill=False)
    except ValidationError:
        return False  # fail closed when a legacy run has ambiguous open deliveries
    if current is None or current.pk != delivery.pk:
        return False
    return actor_can_handle_workflow_stage(
        run=run,
        stage=run.current_stage,
        actor=actor,
        delivery=delivery,
        lock=lock,
    )



def is_workflow_controlled_delivery(delivery):
    # Parent/stale deliveries remain controlled while any active run exists
    # for the same letter; legacy endpoints must never bypass the current stage.
    return _active_run_for_letter(delivery.letter_id) is not None



def _workflow_stage_access_cached(
    *, run, delivery, user, membership_by_association,
    assignment_roles, appointed_unit_ids, delegated_keys, leadership_roles,
):
    """Pure-Python stage predicate over data loaded in batches for the inbox."""
    stage = run.current_stage
    membership = membership_by_association.get(run.letter.association_id)
    if stage is None:
        return False

    if membership is not None and (
        run.pk,
        delivery.pk,
        stage.pk,
        membership.pk,
    ) in delegated_keys:
        return True

    role = stage.assignee_role
    if role in (
        WorkflowStage.AssigneeRole.UNIT,
        WorkflowStage.AssigneeRole.UNIT_STAFF,
        WorkflowStage.AssigneeRole.UNIT_MANAGER,
    ):
        unit = stage.target_unit
        if (
            unit is None
            or not unit.is_active
            or not unit.association.is_active
            or not unit.is_routable
            or unit.association_id != run.letter.association_id
        ):
            return False
        if membership is None:
            return (
                role != WorkflowStage.AssigneeRole.UNIT_MANAGER
                and unit.pk in appointed_unit_ids
            )
        roles = assignment_roles.get((membership.pk, unit.pk), set())
        if role == WorkflowStage.AssigneeRole.UNIT_MANAGER:
            return UnitAssignment.Role.UNIT_MANAGER in roles
        if role == WorkflowStage.AssigneeRole.UNIT_STAFF:
            return bool(roles - {UnitAssignment.Role.UNIT_MANAGER}) or unit.pk in appointed_unit_ids
        return bool(roles) or unit.pk in appointed_unit_ids

    if role == WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE:
        return membership is not None and membership.pk == stage.target_membership_id

    if role == WorkflowStage.AssigneeRole.PRESIDENT:
        return (
            run.letter.association_id,
            AssociationLeadershipAssignment.Role.PRESIDENT,
        ) in leadership_roles

    if role == WorkflowStage.AssigneeRole.INTERNAL_MANAGER:
        return (
            run.letter.association_id,
            AssociationLeadershipAssignment.Role.INTERNAL_MANAGER,
        ) in leadership_roles

    if role == WorkflowStage.AssigneeRole.PREVIOUS_ACTOR:
        previous_actor_id = getattr(run, "_hmb_stage_previous_actor_id", None)
        return (previous_actor_id or run.started_by_id) == user.pk

    return False


def _workflow_delivery_confidentiality_allowed(
    *, delivery, user, active_association_ids, manager_unit_ids,
):
    """Apply the central confidentiality policy with batched access context."""
    # Import the module (rather than a function alias) so policy overrides and
    # tests patching confidentiality.can_view_confidential_delivery_content
    # are respected on this path as well.
    from . import confidentiality

    return confidentiality.can_view_confidential_delivery_content(
        actor=user,
        delivery=delivery,
        active_association_ids=active_association_ids,
        manager_unit_ids=manager_unit_ids,
    )




def has_pending_previous_actor_workflow(user):
    """Whether an active professional member is the exact actor for a live stage."""
    if user is None or not getattr(user, "is_active", False):
        return False

    association_ids = MemberAssociationMembership.objects.filter(
        member_profile__user_id=user.pk,
        member_profile__membership_status="active",
        member_profile__user__is_active=True,
        ended_at__isnull=True,
        association__is_active=True,
    ).values_list("association_id", flat=True)
    previous_actor = WorkflowActionLog.objects.filter(
        workflow_run_id=OuterRef("pk"),
        to_stage_id=OuterRef("current_stage_id"),
    ).order_by("-occurred_at", "-pk").values("actor_id")[:1]

    return WorkflowRun.objects.filter(
        status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
        current_stage__assignee_role=WorkflowStage.AssigneeRole.PREVIOUS_ACTOR,
        current_delivery__recipient_user_id=user.pk,
        current_delivery__letter_id=F("letter_id"),
        letter__association_id__in=association_ids,
    ).annotate(_hmb_previous_actor_id=Subquery(previous_actor)).filter(
        Q(_hmb_previous_actor_id=user.pk)
        | Q(_hmb_previous_actor_id__isnull=True, started_by_id=user.pk)
    ).exists()


def workflow_delivery_ids_for_user(user):
    """Return current workflow deliveries with batch-loaded access context.

    The previous implementation scanned all associations, resolved each
    delivery separately, checked membership/assignments per run, and loaded
    the previous actor per stage. This version scopes runs to the user's active
    associations and batches memberships, assignments, delegation history,
    confidentiality context and previous-stage actors.
    """
    if user is None or not getattr(user, "is_active", False):
        return []

    active_memberships = list(
        StaffMembership.objects.filter(
            user_id=user.pk,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            association__is_active=True,
        ).select_related("association", "user")
    )
    active_appointments = _active_workflow_appointments(user=user)
    appointed_unit_ids = active_unit_appointment_ids(user)
    active_member_associations = set(
        MemberAssociationMembership.objects.filter(
            member_profile__user_id=user.pk,
            member_profile__membership_status="active",
            member_profile__user__is_active=True,
            ended_at__isnull=True,
            association__is_active=True,
        ).values_list("association_id", flat=True)
    )

    membership_by_association = {
        membership.association_id: membership
        for membership in active_memberships
    }
    membership_ids = [membership.pk for membership in active_memberships]
    association_ids = set(membership_by_association)
    association_ids.update(
        appointment.association_id for appointment in active_appointments
    )
    association_ids.update(active_member_associations)
    if appointed_unit_ids:
        association_ids.update(
            OrganizationalUnit.objects.filter(
                pk__in=appointed_unit_ids,
                is_active=True,
                association__is_active=True,
            ).values_list("association_id", flat=True)
        )
    if not association_ids:
        return []

    assignment_rows = UnitAssignment.objects.filter(
        membership_id__in=membership_ids,
        is_active=True,
        ended_at__isnull=True,
        unit__is_active=True,
        unit__association__is_active=True,
    ).values_list("membership_id", "unit_id", "role")
    assignment_roles = {}
    manager_unit_ids = set()
    for membership_id, unit_id, role in assignment_rows:
        assignment_roles.setdefault((membership_id, unit_id), set()).add(role)
        if role == UnitAssignment.Role.UNIT_MANAGER:
            manager_unit_ids.add(unit_id)

    appointment_history = _appointment_history_pairs(
        association_ids=association_ids
    )
    leadership_roles = {
        (appointment.association_id, appointment.position.code)
        for appointment in active_appointments
    }
    legacy_leadership_pairs = active_association_leadership(user).filter(
        association_id__in=association_ids
    ).values_list("association_id", "role")
    for association_id, role in legacy_leadership_pairs:
        if (association_id, role) not in appointment_history:
            leadership_roles.add((association_id, role))

    previous_actor = WorkflowActionLog.objects.filter(
        workflow_run_id=OuterRef("pk"),
        to_stage_id=OuterRef("current_stage_id"),
    ).order_by("-occurred_at", "-pk").values("actor_id")[:1]

    related_paths = [
        "current_stage__target_unit",
        "current_stage__target_membership",
        "current_stage__delegation_unit",
        "letter__association",
        "started_by",
        "current_delivery",
        "current_delivery__letter",
    ]
    for depth in range(1, 9):
        parent_path = "__".join(["current_delivery"] + ["parent_delivery"] * depth)
        related_paths.extend((parent_path, parent_path + "__recipient_unit"))

    runs = list(
        WorkflowRun.objects.filter(
            status__in=(WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD),
            current_stage__isnull=False,
            letter__association_id__in=association_ids,
        )
        .annotate(_hmb_stage_previous_actor_id=Subquery(previous_actor))
        .select_related(*related_paths)
        .order_by("pk")
    )
    if not runs:
        return []

    # Legacy runtime rows may predate current_delivery. Resolve all of them in
    # one query, without mutating state during a GET. Ambiguous rows fail closed.
    legacy_runs = [run for run in runs if not run.current_delivery_id]
    legacy_delivery_by_letter = {}
    if legacy_runs:
        legacy_letter_ids = {run.letter_id for run in legacy_runs}
        legacy_deliveries = (
            Delivery.objects.filter(
                letter_id__in=legacy_letter_ids,
                status__in=ACTIVE_DELIVERY_STATUSES,
            )
            .select_related("letter", "recipient_unit", "recipient_user")
            .order_by("letter_id", "-sent_at", "-pk")
        )
        candidates_by_letter = {}
        for delivery in legacy_deliveries:
            candidates = candidates_by_letter.setdefault(delivery.letter_id, [])
            if len(candidates) < 2:
                candidates.append(delivery)
        for letter_id, candidates in candidates_by_letter.items():
            if len(candidates) == 1:
                legacy_delivery_by_letter[letter_id] = candidates[0]

    delivery_by_run = {}
    for run in runs:
        delivery = run.current_delivery if run.current_delivery_id else legacy_delivery_by_letter.get(run.letter_id)
        if delivery is not None and delivery.letter_id == run.letter_id:
            delivery_by_run[run.pk] = delivery

    if not delivery_by_run:
        return []

    delivery_ids = {delivery.pk for delivery in delivery_by_run.values()}
    run_ids = set(delivery_by_run)
    stage_ids = {run.current_stage_id for run in runs if run.pk in delivery_by_run}
    delegated_keys = set()
    delegated_rows = WorkflowActionLog.objects.filter(
        workflow_run_id__in=run_ids,
        created_delivery_id__in=delivery_ids,
        to_stage_id__in=stage_ids,
        delegated_to_id__in=membership_ids,
        action=WorkflowStage.Action.DELEGATE,
    ).values_list(
        "workflow_run_id", "created_delivery_id", "to_stage_id", "delegated_to_id", "metadata"
    )
    for workflow_run_id, child_delivery_id, stage_id, membership_id, metadata in delegated_rows:
        delegation_unit_id = (metadata or {}).get("delegation_unit_id")
        if delegation_unit_id and (membership_id, delegation_unit_id) in assignment_roles:
            delegated_keys.add((workflow_run_id, child_delivery_id, stage_id, membership_id))

    visible_ids = []
    active_association_ids = set(membership_by_association) | active_member_associations
    for run in runs:
        delivery = delivery_by_run.get(run.pk)
        if delivery is None or delivery.status not in ACTIVE_DELIVERY_STATUSES:
            continue
        if not _workflow_stage_access_cached(
            run=run,
            delivery=delivery,
            user=user,
            membership_by_association=membership_by_association,
            assignment_roles=assignment_roles,
            appointed_unit_ids=appointed_unit_ids,
            delegated_keys=delegated_keys,
            leadership_roles=leadership_roles,
        ):
            continue
        if not _workflow_delivery_confidentiality_allowed(
            delivery=delivery,
            user=user,
            active_association_ids=active_association_ids,
            manager_unit_ids=manager_unit_ids,
        ):
            continue
        visible_ids.append(delivery.pk)

    return visible_ids

def _resolve_stage_recipient(*, run, stage, previous_actor=None):
    """Resolve current unit/user using current association records, not constants."""
    unit_roles = (
        WorkflowStage.AssigneeRole.UNIT,
        WorkflowStage.AssigneeRole.UNIT_MANAGER,
        WorkflowStage.AssigneeRole.UNIT_STAFF,
    )
    if stage.assignee_role in unit_roles:
        unit = stage.target_unit
        if (
            not unit
            or not unit.is_active
            or not unit.association.is_active
            or not unit.is_routable
            or unit.association_id != run.letter.association_id
        ):
            raise ValidationError("واحد مسئول این مرحله دیگر فعال، قابل ارجاع یا متعلق به کانون نامه نیست.")
        return unit, None

    if stage.assignee_role == WorkflowStage.AssigneeRole.SPECIFIC_EMPLOYEE:
        membership = StaffMembership.objects.select_for_update(of=("self",)).select_related("user").get(
            pk=stage.target_membership_id,
        )
    elif stage.assignee_role in (
        WorkflowStage.AssigneeRole.PRESIDENT,
        WorkflowStage.AssigneeRole.INTERNAL_MANAGER,
    ):
        role_code = (
            WorkflowStage.AssigneeRole.PRESIDENT
            if stage.assignee_role == WorkflowStage.AssigneeRole.PRESIDENT
            else WorkflowStage.AssigneeRole.INTERNAL_MANAGER
        )
        appointed_user = _active_appointment_user(
            association_id=run.letter.association_id,
            role_code=role_code,
            lock=True,
        )
        if appointed_user is not None:
            return None, appointed_user

        # Compatibility path for associations that have not yet created any
        # appointment history for this role. If new-model history exists but
        # has no valid active holder, _active_appointment_user raises above.
        legacy_role = (
            AssociationLeadershipAssignment.Role.PRESIDENT
            if role_code == WorkflowStage.AssigneeRole.PRESIDENT
            else AssociationLeadershipAssignment.Role.INTERNAL_MANAGER
        )
        assignment = (
            AssociationLeadershipAssignment.objects.select_for_update(of=("self",)).filter(
                association_id=run.letter.association_id,
                role=legacy_role,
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
        membership = StaffMembership.objects.select_for_update(of=("self",)).filter(
            user=previous_actor_user,
            association_id=run.letter.association_id,
            status=StaffMembership.Status.ACTIVE,
            ended_at__isnull=True,
            user__is_active=True,
        ).first()
        if membership is None:
            # A previous actor may be an association-appointed member (for
            # example, the president). Lock the professional membership so it
            # cannot end between recipient resolution and the workflow commit.
            member_membership = (
                MemberAssociationMembership.objects
                .select_for_update(of=("self",))
                .select_related("member_profile__user")
                .filter(
                    member_profile__user_id=previous_actor_user.pk,
                    association_id=run.letter.association_id,
                    ended_at__isnull=True,
                    member_profile__membership_status="active",
                    member_profile__user__is_active=True,
                    association__is_active=True,
                )
                .first()
            )
            if member_membership is not None:
                return None, previous_actor_user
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
    delegated_unit_id=None, ip_address=None, user_agent="",
):
    """Apply one configured workflow action under row locks and append-only audit."""
    # Per-letter lock order: Letter -> WorkflowRun -> Delivery -> Stage.
    # Association-wide configuration and registry writes use their own locks;
    # stage actions do not take that shared lock, so unrelated letters progress
    # concurrently. Appointment and membership rows are locked only as needed
    # after the current run/delivery has been identified.
    delivery_hint = Delivery.objects.only("letter_id").get(pk=delivery_id)
    locked_letter = Letter.objects.select_for_update(of=("self",)).only("pk", "status").get(
        pk=delivery_hint.letter_id
    )
    if locked_letter.status == Letter.Status.ARCHIVED:
        raise ValidationError(
            "نامه بایگانی نهایی شده است؛ ابتدا باید با مجوز از بایگانی بازگشایی شود."
        )
    run = (
        WorkflowRun.objects.select_for_update(of=("self",))
        .select_related("version", "letter__association", "started_by")
        .get(letter_id=delivery_hint.letter_id)
    )
    if run.status not in (WorkflowRun.Status.RUNNING, WorkflowRun.Status.ON_HOLD):
        raise ValidationError("گردش کار این نامه قبلاً پایان یافته است.")

    current_delivery = _active_delivery_for_run(run, lock=True)
    if current_delivery is None or current_delivery.pk != delivery_id:
        raise ValidationError("این ارجاع دیگر مرحله جاری گردش کار نیست؛ صفحه را تازه‌سازی کنید.")
    stage = WorkflowStage.objects.select_for_update(of=("self",)).select_related(
        "target_unit", "target_membership__user", "delegation_unit", "version__definition__association"
    ).get(pk=run.current_stage_id)

    if action not in WorkflowStage.Action.values:
        raise ValidationError("اقدام درخواستی معتبر نیست.")
    delegated_actor_membership = delegated_membership_for_delivery(
        actor=actor, run=run, delivery=current_delivery, lock=True
    )
    if action == WorkflowStage.Action.COMPLETE_DELEGATION:
        if delegated_actor_membership is None:
            raise PermissionDenied("فقط کارمند دریافت‌کننده همین واگذاری می‌تواند گزارش را به مقام ارجاع‌دهنده بازگرداند.")
    elif delegated_actor_membership is not None and action != WorkflowStage.Action.COMMENT:
        raise PermissionDenied("کارمند ارجاع‌گیرنده فقط مجاز به ثبت نظر یا ارسال گزارش بررسی است و اختیار تصمیم نهایی ندارد.")
    if run.status == WorkflowRun.Status.ON_HOLD and action not in (
        WorkflowStage.Action.RESUME, WorkflowStage.Action.COMMENT,
    ):
        raise ValidationError("گردش کار متوقف است؛ ابتدا آن را ادامه دهید.")
    if run.status == WorkflowRun.Status.RUNNING and action == WorkflowStage.Action.RESUME:
        raise ValidationError("این گردش کار در وضعیت توقف نیست.")
    if action not in (WorkflowStage.Action.RESUME, WorkflowStage.Action.COMPLETE_DELEGATION):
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

    # Conflict-of-interest guard: the submitting lawyer may monitor their own
    # request, but cannot decide it through an organizational appointment.
    # They may issue a documented delegation or a non-decisional comment only.
    if is_online_request_owner(actor=actor, letter_id=run.letter_id) and action not in (
        WorkflowStage.Action.DELEGATE,
        WorkflowStage.Action.COMMENT,
        WorkflowStage.Action.RESUME,
    ):
        raise PermissionDenied(
            "برای جلوگیری از تعارض منافع، درخواست شخصی شما باید توسط مسئول دیگری بررسی و تصمیم‌گیری شود."
        )

    now = timezone.now()
    note = (description or "").strip()
    if action in (
        WorkflowStage.Action.REJECT,
        WorkflowStage.Action.RETURN,
        WorkflowStage.Action.REQUEST_CHANGES,
        WorkflowStage.Action.HOLD,
        WorkflowStage.Action.COMMENT,
        WorkflowStage.Action.DELEGATE,
        WorkflowStage.Action.COMPLETE_DELEGATION,
    ) and not note:
        raise ValidationError("برای رد، بازگشت، درخواست اصلاح، توقف، ثبت نظر یا واگذاری، درج توضیح الزامی است.")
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
    returned_to_delivery = None
    delegated_membership = None

    if action == WorkflowStage.Action.DELEGATE:
        if not stage.target_unit_id and stage.assignee_role not in (
            WorkflowStage.AssigneeRole.PRESIDENT,
            WorkflowStage.AssigneeRole.INTERNAL_MANAGER,
        ):
            raise PermissionDenied("واگذاری مستقیم فقط در مرحله واحد مسئول یا مرحله ریاست و مدیریت مجاز است.")
        if stage.target_unit_id:
            if delegated_unit_id and delegated_unit_id != stage.target_unit_id:
                raise ValidationError("واگذاری این مرحله فقط به واحد مسئول تعریف‌شده مجاز است.")
            delegation_unit_id = stage.target_unit_id
        else:
            delegation_unit_id = delegated_unit_id or stage.delegation_unit_id
        if stage.delegation_unit_id and delegation_unit_id != stage.delegation_unit_id:
            raise ValidationError("واگذاری این مرحله فقط به واحد محدودشده در تنظیمات گردش کار مجاز است.")
        if not delegation_unit_id:
            raise ValidationError("برای واگذاری از سمت مدیریتی، واحد مقصد را انتخاب کنید.")
        try:
            delegation_unit = OrganizationalUnit.objects.select_for_update(of=("self",)).select_related(
                "association"
            ).get(pk=delegation_unit_id)
        except OrganizationalUnit.DoesNotExist:
            raise ValidationError("واحد مقصد واگذاری پیدا نشد.")
        if (
            delegation_unit.association_id != run.letter.association_id
            or not delegation_unit.is_active
            or not delegation_unit.association.is_active
        ):
            raise ValidationError("واحد مقصد واگذاری فعال یا متعلق به کانون همین نامه نیست.")
        try:
            delegated_membership = StaffMembership.objects.select_for_update(of=("self",)).select_related(
                "user", "association"
            ).get(
                pk=delegated_membership_id,
                association_id=run.letter.association_id,
                status=StaffMembership.Status.ACTIVE,
                ended_at__isnull=True,
                user__is_active=True,
                assignments__unit_id=delegation_unit_id,
                assignments__is_active=True,
                assignments__ended_at__isnull=True,
            )
            if delegated_membership.user_id == actor.pk:
                raise StaffMembership.DoesNotExist
        except (StaffMembership.DoesNotExist, TypeError, ValueError):
            raise ValidationError("کارمند انتخاب‌شده عضو فعال واحد مقصد واگذاری نیست یا نمی‌تواند خودِ اقدام‌کننده باشد.")
        active_assignment = UnitAssignment.objects.select_for_update(of=("self",)).filter(
            membership=delegated_membership,
            unit=delegation_unit,
            is_active=True,
            ended_at__isnull=True,
            unit__is_active=True,
            unit__association_id=run.letter.association_id,
        ).first()
        if active_assignment is None:
            raise ValidationError("انتساب کارمند به واحد مقصد هم‌زمان تغییر کرده است؛ فهرست را تازه‌سازی کنید.")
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
        metadata["delegated_parent_status"] = current_delivery.status
        current_delivery.status = Delivery.Status.FORWARDED
        current_delivery.completed_at = now
        current_delivery.save(update_fields=("status", "completed_at"))
        metadata.update({
            "to_stage_id": stage.pk,
            "delegated_membership_id": delegated_membership.pk,
            "delegation_unit_id": delegation_unit.pk,
            "delegation_unit_name": delegation_unit.name,
        })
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

    elif action == WorkflowStage.Action.COMPLETE_DELEGATION:
        delegation_log = WorkflowActionLog.objects.select_for_update(of=("self",)).filter(
            workflow_run=run,
            created_delivery=current_delivery,
            action=WorkflowStage.Action.DELEGATE,
            delegated_to=delegated_actor_membership,
            to_stage=stage,
        ).order_by("-occurred_at", "-pk").first()
        if delegation_log is None or current_delivery.parent_delivery_id != delegation_log.delivery_id:
            raise ValidationError("سوابق واگذاری با تحویل جاری سازگار نیست؛ گزارش بازگردانده نشد.")
        parent_delivery = Delivery.objects.select_for_update(of=("self",)).get(pk=delegation_log.delivery_id)
        if parent_delivery.status != Delivery.Status.FORWARDED:
            raise ValidationError("تحویل مقام ارجاع‌دهنده دیگر در وضعیت انتظار گزارش نیست.")
        previous_status = (delegation_log.metadata or {}).get("delegated_parent_status")
        active_statuses = {
            Delivery.Status.PENDING,
            Delivery.Status.RECEIVED,
            Delivery.Status.READ,
            Delivery.Status.IN_PROGRESS,
        }
        if previous_status not in active_statuses:
            previous_status = Delivery.Status.PENDING

        current_delivery.status = Delivery.Status.COMPLETED
        current_delivery.completed_at = now
        current_delivery.save(update_fields=("status", "completed_at"))
        parent_delivery.status = previous_status
        parent_delivery.completed_at = None
        parent_delivery.save(update_fields=("status", "completed_at"))
        metadata.update({
            "delegation_completed": True,
            "delegation_log_id": delegation_log.pk,
            "delegated_membership_id": delegated_actor_membership.pk,
            "returned_to_delivery_id": parent_delivery.pk,
        })
        run.current_delivery = parent_delivery
        run.save(update_fields=("current_delivery",))
        _workflow_event(
            delivery=current_delivery,
            event_type=DeliveryEvent.Type.COMPLETED,
            actor=actor,
            description=note,
            metadata=metadata,
        )
        _workflow_event(
            delivery=parent_delivery,
            event_type=DeliveryEvent.Type.NOTE_ADDED,
            actor=actor,
            description=f"گزارش کارمند ارجاع‌گیرنده:\n{note}",
            metadata=metadata,
        )
        returned_to_delivery = parent_delivery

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
            WorkflowStage.Action.COMPLETE_DELEGATION,
        ) else None),
        delegated_to=delegated_membership,
        description=note,
        metadata=metadata,
    )
    return run, returned_to_delivery or created_delivery or current_delivery


# HMB_SECRETARIAT_PRESIDENT_REVIEW_V1
SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY = "secretariat-president-review"


def _get_secretariat_president_review_version(*, association_id, lock=False):
    versions = WorkflowVersion.objects.filter(
        definition__association_id=association_id,
        definition__direction=WorkflowDefinition.Direction.INCOMING,
        definition__selection_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
        definition__is_default=False,
        definition__is_enabled=True,
        definition__association__is_active=True,
        status=WorkflowVersion.Status.ACTIVE,
    ).select_related("definition")
    if lock:
        versions = versions.select_for_update(of=("self",))
    version = versions.order_by("-version_number", "-pk").first()
    if version is None:
        raise ValidationError(
            "گردش‌کار انتخابی ارجاع به رئیس کانون هنوز پیکربندی و منتشر نشده است."
        )

    stages = list(version.stages.select_related("target_unit").order_by("position", "pk"))
    required_president_actions = {
        WorkflowStage.Action.DELEGATE,
        WorkflowStage.Action.APPROVE,
        WorkflowStage.Action.REJECT,
        WorkflowStage.Action.RETURN,
    }
    if (
        len(stages) != 2
        or stages[0].assignee_role != WorkflowStage.AssigneeRole.UNIT
        or stages[0].target_unit_id is None
        or WorkflowStage.Action.REFER not in (stages[0].allowed_actions or [])
        or stages[1].assignee_role != WorkflowStage.AssigneeRole.PRESIDENT
        or stages[1].target_unit_id is not None
        or stages[1].delegation_unit_id is not None
        or not required_president_actions.issubset(set(stages[1].allowed_actions or []))
    ):
        raise ValidationError(
            "ساختار گردش‌کار ارجاع به رئیس کانون با الگوی دبیرخانه، ریاست و واگذاری کارمند سازگار نیست."
        )
    return version


def _validate_secretariat_president_review_start(*, delivery, actor, lock=False):
    """Raise unless actor may selectively send this exact intake delivery to President."""
    if actor is None or not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise PermissionDenied("برای ارجاع نامه به رئیس کانون باید با حساب فعال وارد شوید.")

    letter = delivery.letter
    unit = delivery.recipient_unit
    if (
        letter.direction != Letter.Direction.INCOMING
        or letter.status != Letter.Status.REGISTERED
        or delivery.parent_delivery_id is not None
        or unit is None
        or delivery.recipient_user_id is not None
        or not unit.is_active
        or not unit.is_routable
        or not unit.association.is_active
        or unit.association_id != letter.association_id
        or not (
            unit.unit_type == OrganizationalUnit.UnitType.SECRETARIAT
            or (unit.code or "").casefold() == "secretariat"
        )
    ):
        raise ValidationError(
            "فقط نامه وارده ثبت‌شده در تحویل اصلی و فعال دبیرخانه قابل ارجاع انتخابی به رئیس است."
        )

    if delivery.status not in ACTIVE_DELIVERY_STATUSES:
        raise ValidationError("وضعیت فعلی نامه برای ارجاع به رئیس کانون مناسب نیست.")
    if delivery.child_deliveries.exists():
        raise ValidationError("این نامه قبلاً ارجاع شده است و از این مسیر قابل ارسال مجدد نیست.")
    if WorkflowRun.objects.filter(letter_id=letter.pk).exists():
        raise ValidationError("این نامه قبلاً وارد یک گردش‌کار شده است.")

    membership = _active_membership_for_actor(
        actor=actor,
        association_id=letter.association_id,
        lock=lock,
    )
    if membership is None:
        raise PermissionDenied("برای ارجاع نامه باید همکاری فعال با همین کانون داشته باشید.")

    assignments = UnitAssignment.objects.filter(
        membership=membership,
        unit_id=unit.pk,
        is_active=True,
        ended_at__isnull=True,
        unit__is_active=True,
        unit__association_id=letter.association_id,
    )
    if lock:
        assignments = assignments.select_for_update(of=("self",))
    is_manager = assignments.filter(role=UnitAssignment.Role.UNIT_MANAGER).exists()
    is_staff = assignments.filter(role=UnitAssignment.Role.STAFF).exists()
    if not is_manager and not is_staff:
        raise PermissionDenied("فقط کارمند یا مسئول فعال واحد دبیرخانه مجاز به ارجاع این نامه است.")
    if not is_manager and delivery.assigned_by_id == actor.pk:
        raise PermissionDenied("برای رعایت تفکیک وظایف، ثبت‌کننده اولیه نمی‌تواند خودش همان نامه را به ریاست ارجاع کند.")

    from .confidentiality import can_view_confidential_delivery_content

    if not can_view_confidential_delivery_content(actor=actor, delivery=delivery):
        raise PermissionDenied("شما مجاز به مشاهده یا ارجاع محتوای این نامه محرمانه نیستید.")

    version = _get_secretariat_president_review_version(
        association_id=letter.association_id,
        lock=lock,
    )
    first_stage = version.stages.filter(position=1).first()
    if first_stage is None or first_stage.target_unit_id != unit.pk:
        raise ValidationError("واحد مرحله دبیرخانه در گردش‌کار با واحد گیرنده این نامه مطابقت ندارد.")
    return membership, version


def can_start_secretariat_president_review(*, delivery, actor):
    """Read-only predicate for showing the dedicated Secretariat -> President button."""
    try:
        _validate_secretariat_president_review_start(
            delivery=delivery,
            actor=actor,
            lock=False,
        )
        return True
    except (PermissionDenied, ValidationError, AttributeError, TypeError, ValueError):
        return False


@transaction.atomic
def start_secretariat_president_review(*, delivery_id, actor, description=""):
    """Start the non-default President workflow for one selected Secretariat letter."""
    delivery_hint = Delivery.objects.only("letter_id").get(pk=delivery_id)
    association_id = Letter.objects.only("association_id").get(pk=delivery_hint.letter_id).association_id
    Association.objects.select_for_update().get(pk=association_id)
    letter = Letter.objects.select_for_update(of=("self",)).select_related("association").get(
        pk=delivery_hint.letter_id,
    )
    # Respect the global Letter -> WorkflowRun -> Delivery lock ordering used
    # by the runtime transition service.
    list(
        WorkflowRun.objects.select_for_update(of=("self",))
        .filter(letter_id=letter.pk)
        .values_list("pk", flat=True)
    )
    delivery = Delivery.objects.select_for_update(of=("self",)).select_related(
        "letter", "recipient_unit", "recipient_unit__association"
    ).get(pk=delivery_id, letter_id=letter.pk)
    _validate_secretariat_president_review_start(
        delivery=delivery,
        actor=actor,
        lock=True,
    )

    run = start_letter_workflow_if_configured(
        letter=letter,
        actor=actor,
        workflow_key=SECRETARIAT_PRESIDENT_REVIEW_WORKFLOW_KEY,
        delivery=delivery,
    )
    if run is None or run.current_stage is None:
        raise ValidationError("گردش‌کار انتخابی برای این نامه آغاز نشد.")
    if run.current_stage.assignee_role != WorkflowStage.AssigneeRole.UNIT:
        raise ValidationError("مرحله آغازین گردش‌کار انتخابی معتبر نیست.")

    note = (description or "").strip() or "ارجاع انتخابی دبیرخانه به رئیس کانون برای بررسی و صدور دستور."
    perform_workflow_action(
        delivery_id=run.current_delivery_id,
        actor=actor,
        action=WorkflowStage.Action.REFER,
        description=note,
    )
    run.refresh_from_db()
    return run
