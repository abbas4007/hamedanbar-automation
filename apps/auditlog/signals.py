from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import PurePosixPath

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver

from .context import current_audit_context
from .models import AuditEvent
from .services import consume_pending_profile_photo, record_event, log_login_failed, log_login_succeeded, log_logout

logger = logging.getLogger("apps.auditlog")

# Only fields relevant to accountability are observed. Sensitive field values
# are never copied into the audit record; changed field names are retained.
TRACKED_MODELS = {
    "members.MemberProfile" : (
        "profile_photo", "member_type", "membership_status", "license_number",
        "national_code", "membership_date", "office_phone", "office_address",
        "postal_code", "education_level", "education_field", "university_name",
        "graduation_year", "practice_areas", "notes", "user",
    ),
    "members.ProfilePhotoEditWindow" : (
        "starts_at", "ends_at", "is_active", "created_by",
    ),
    "organizations.Association" : ("name", "code", "is_active"),
    "organizations.OrganizationalUnit" : (
        "association", "name", "code", "parent", "unit_type", "is_active",
    ),
    "organizations.StaffMembership" : (
        "user", "association", "employee_number", "status", "joined_at", "ended_at",
    ),
    "organizations.UnitAssignment" : (
        "membership", "unit", "title", "role", "is_primary", "is_active",
        "started_at", "ended_at",
    ),
    "organizations.AssociationLeadershipAssignment" : (
        "association", "membership", "role", "started_at", "ended_at",
    ),
    "organizations.MemberAssociationMembership" : (
        "member_profile", "association", "started_at", "ended_at", "created_by",
    ),
    "organizations.OrganizationalPosition" : (
        "association", "code", "title", "scope", "unit_type",
        "max_active_holders", "allow_members", "eligible_member_types",
        "allow_staff", "is_active",
    ),
    "organizations.OrganizationalAppointment" : (
        "association", "unit", "position",
        "member_association_membership", "staff_membership",
        "position_title_snapshot", "started_at", "ended_at",
        "created_by", "notes",
    ),
    "secretariat.Letter" : (
        "direction", "status", "registration_number", "confidentiality",
        "dispatch_date", "dispatch_method", "dispatch_tracking_number",
        "recipient_name", "recipient_organization", "recipient_department",
    ),
    "secretariat.Delivery" : (
        "letter", "parent_delivery", "recipient_unit", "recipient_user",
        "assigned_by", "status", "received_at", "read_at", "completed_at",
    ),
    "secretariat.WorkflowDefinition" : (
        "association", "name", "code", "direction", "is_active",
    ),
    "secretariat.WorkflowVersion" : (
        "definition", "version_number", "status", "published_at",
    ),
    "secretariat.WorkflowStage" : (
        "version", "name", "order", "stage_type", "assigned_role",
    ),
    "secretariat.WorkflowRun" : (
        "definition", "version", "current_stage", "status", "started_by",
        "completed_at",
    ),
    "secretariat.OnlineRequest" : (
        "request_type", "status", "reviewed_by", "reviewed_at", "registered_letter",
    ),
    "secretariat.OnlineRequestAttachment" : (
        "online_request", "content_type", "size", "sha256",
    ),
}

SAFE_VALUE_FIELDS = {
    "member_type", "membership_status", "education_level", "graduation_year",
    "is_active", "is_staff", "is_superuser", "is_primary", "status", "role",
    "direction", "confidentiality", "dispatch_method", "dispatch_date",
    "starts_at", "ends_at", "joined_at", "ended_at", "started_at",
    "association_id", "unit_id", "parent_id", "membership_id", "user_id",
    "created_by_id", "position", "code", "registration_number",
    "member_profile_id",
    "member_association_membership_id",
    "staff_membership_id",
    "scope",
    "unit_type",
    "max_active_holders",
    "allow_members",
    "allow_staff",
    "title",
    "position_title_snapshot",
    "member_profile_id",
    "member_association_membership_id",
    "staff_membership_id",
    "scope",
    "unit_type",
    "max_active_holders",
    "allow_members",
    "allow_staff",
    "title",
    "position_title_snapshot",
}


def _field_map(model, names) :
    result = []
    for name in names :
        try :
            field = model._meta.get_field(name)
        except Exception :
            continue
        if not getattr(field, "concrete", False) or getattr(field, "many_to_many", False) :
            continue
        result.append(field)
    return result


def _field_value(instance, field) :
    if getattr(field, "is_relation", False) :
        return getattr(instance, field.attname, None)
    value = getattr(instance, field.attname, None)
    if hasattr(value, "name") and field.get_internal_type() in {"FileField", "ImageField"} :
        return value.name or ""
    return value


def _serialize_value(field, value) :
    name = field.name
    if name in {"profile_photo"} :
        return PurePosixPath(str(value or "")).name if value else ""
    if name in SAFE_VALUE_FIELDS or field.attname in SAFE_VALUE_FIELDS :
        if value is None or isinstance(value, (bool, int, float, str)) :
            return str(value)[:180] if isinstance(value, str) else value
        if isinstance(value, (date, datetime)) :
            return value.isoformat()
    return "[مقدار محرمانه ثبت نشد]"


def _target_label(model, instance) :
    label = model._meta.verbose_name
    if model._meta.label_lower == "members.memberprofile" :
        return f"پرونده عضویت #{instance.pk}؛ حساب کاربری #{getattr(instance, 'user_id', '')}"
    if model._meta.label_lower.startswith("organizations.") :
        name = getattr(instance, "name", "")
        return f"{label} #{instance.pk}" + (f" – {str(name)[:100]}" if name else "")
    return f"{label} #{instance.pk}"


def _snapshot(model, instance, fields) :
    if not instance.pk :
        return None
    names = [field.attname for field in fields]
    try :
        return model._base_manager.filter(pk = instance.pk).values(*names).first()
    except Exception :
        logger.exception("Could not snapshot tracked model %s", model._meta.label)
        return None


def _record_model_event(model, instance, *, created=False, deleted=False, before=None) :
    fields = _field_map(model, TRACKED_MODELS.get(model._meta.label, ()))
    changed = []
    changes = {}
    after = {}
    for field in fields :
        old_value = before.get(field.attname) if before else None
        new_value = _field_value(instance, field)
        after[field.attname] = new_value
        has_changed = created or deleted or old_value != new_value
        if not has_changed :
            continue
        changed.append(field.name)
        changes[field.name] = {
            "before" : _serialize_value(field, old_value),
            "after" : _serialize_value(field, new_value),
        }

    if not changed :
        return

    label = model._meta.label_lower
    is_member_profile = label == "members.memberprofile"
    old_name = before.get("profile_photo") if before else ""
    new_name = (
        _field_value(instance, model._meta.get_field("profile_photo")) or ""
        if is_member_profile else ""
    )
    # A new profile with an empty FileField is not a photo deletion event.
    photo_changed = (
            is_member_profile
            and "profile_photo" in changed
            and old_name != new_name
            and bool(old_name or new_name)
    )
    other_changed = [name for name in changed if not (photo_changed and name == "profile_photo")]

    if photo_changed :
        if new_name :
            action = "profile_photo.uploaded" if not old_name else "profile_photo.replaced"
        else :
            action = "profile_photo.removed"
        consume_pending_profile_photo(getattr(instance, "user_id", None), new_name or old_name)
        record_event(
            action,
            category = "member_profile",
            result = AuditEvent.Result.SUCCESS,
            summary = "عکس پروفایل عضو بارگذاری، جایگزین یا حذف شد.",
            target_app = model._meta.app_label,
            target_model = model._meta.object_name,
            target_object_id = instance.pk,
            target_label = _target_label(model, instance),
            changed_fields = ["profile_photo"],
            changes = {"profile_photo" : {
                "before_file" : PurePosixPath(str(old_name)).name if old_name else "",
                "after_file" : PurePosixPath(str(new_name)).name if new_name else "",
            }},
            metadata = {"member_user_id" : getattr(instance, "user_id", None)},
        )

    if other_changed :
        action = "model.deleted" if deleted else "model.created" if created else "model.updated"
        record_event(
            action,
            category = "model_change",
            result = AuditEvent.Result.SUCCESS,
            summary = f"{model._meta.verbose_name} {'حذف' if deleted else 'ایجاد' if created else 'ویرایش'} شد.",
            target_app = model._meta.app_label,
            target_model = model._meta.object_name,
            target_object_id = instance.pk,
            target_label = _target_label(model, instance),
            changed_fields = other_changed,
            changes = {key : changes[key] for key in other_changed},
        )
    elif created and not photo_changed :
        record_event(
            "model.created",
            category = "model_change",
            result = AuditEvent.Result.SUCCESS,
            summary = f"{model._meta.verbose_name} ایجاد شد.",
            target_app = model._meta.app_label,
            target_model = model._meta.object_name,
            target_object_id = instance.pk,
            target_label = _target_label(model, instance),
            changed_fields = changed,
            changes = changes,
        )


def _pre_save(sender, instance, **kwargs) :
    fields = _field_map(sender, TRACKED_MODELS.get(sender._meta.label, ()))
    instance._auditlog_before = _snapshot(sender, instance, fields)


def _post_save(sender, instance, created, **kwargs) :
    before = getattr(instance, "_auditlog_before", None)
    try :
        _record_model_event(sender, instance, created = created, before = before)
    except Exception :
        logger.exception("Model audit failed for %s pk=%s", sender._meta.label, instance.pk)
    finally :
        if hasattr(instance, "_auditlog_before") :
            delattr(instance, "_auditlog_before")


def _pre_delete(sender, instance, **kwargs) :
    fields = _field_map(sender, TRACKED_MODELS.get(sender._meta.label, ()))
    before = _snapshot(sender, instance, fields)
    # Deleted model is still readable here; record before the row disappears.
    try :
        _record_model_event(sender, instance, deleted = True, before = before)
    except Exception :
        logger.exception("Model deletion audit failed for %s pk=%s", sender._meta.label, instance.pk)


def _register_tracked_models() :
    for label in TRACKED_MODELS :
        try :
            model = apps.get_model(label)
        except LookupError :
            continue
        pre_save.connect(_pre_save, sender = model, weak = False, dispatch_uid = f"audit-pre-{label}")
        post_save.connect(_post_save, sender = model, weak = False, dispatch_uid = f"audit-post-{label}")
        pre_delete.connect(_pre_delete, sender = model, weak = False, dispatch_uid = f"audit-delete-{label}")

    # Track the configured custom user model without persisting passwords,
    # OTPs or personal-data values.
    user_model = get_user_model()
    user_fields = (
        "username", "email", "first_name", "last_name", "mobile", "phone_number",
        "is_active", "is_staff", "is_superuser", "password",
    )
    TRACKED_MODELS[user_model._meta.label] = user_fields
    pre_save.connect(_pre_save, sender = user_model, weak = False, dispatch_uid = "audit-pre-user")
    post_save.connect(_post_save, sender = user_model, weak = False, dispatch_uid = "audit-post-user")
    pre_delete.connect(_pre_delete, sender = user_model, weak = False, dispatch_uid = "audit-delete-user")

    group_fields = ("name",)
    TRACKED_MODELS[Group._meta.label] = group_fields
    pre_save.connect(_pre_save, sender = Group, weak = False, dispatch_uid = "audit-pre-auth-group")
    post_save.connect(_post_save, sender = Group, weak = False, dispatch_uid = "audit-post-auth-group")
    pre_delete.connect(_pre_delete, sender = Group, weak = False, dispatch_uid = "audit-delete-auth-group")


def _register_permission_signals() :
    User = get_user_model()
    relations = []
    for field_name, relation_name in (("groups", "user_groups"), ("user_permissions", "user_permissions")) :
        try :
            through = getattr(User, field_name).through
        except Exception :
            continue
        relations.append((through, relation_name))
    try :
        relations.append((Group.permissions.through, "group_permissions"))
    except Exception :
        pass
    for index, (through, relation_name) in enumerate(relations) :
        # A stable receiver closure is needed to label multiple m2m through models.
        def receiver(sender, instance, action, reverse, model, pk_set, _relation=relation_name, **kwargs) :
            relation = _relation
            if action in {"post_add", "post_remove", "post_clear"} :
                operation = {"post_add" : "added", "post_remove" : "removed", "post_clear" : "cleared"}[action]
                ids = sorted(str(value) for value in (pk_set or []))[:200]
                target = instance.__class__
                record_event(
                    f"permissions.{relation}_{operation}",
                    category = "authorization",
                    result = AuditEvent.Result.SUCCESS,
                    summary = "عضویت گروهی یا مجوزهای دسترسی تغییر کرد.",
                    target_app = target._meta.app_label,
                    target_model = target._meta.object_name,
                    target_object_id = instance.pk,
                    target_label = f"{target._meta.verbose_name} #{instance.pk}",
                    changed_fields = [relation],
                    changes = {relation : {"operation" : operation, "related_ids" : ids}},
                    metadata = {
                        "reverse_relation" : bool(reverse),
                        "related_model" : model._meta.label,
                        "all_related" : action == "post_clear",
                    },
                )

        m2m_changed.connect(receiver, sender = through, weak = False, dispatch_uid = f"audit-m2m-{relation_name}")


def _extract_admin_change_fields(log_entry, model_class=None) :
    """Extract field labels from Django's JSON LogEntry change_message.

    Django Admin stores changed field *labels*, not before/after values. We map
    labels back to model field names where possible and preserve the original
    labels separately. No object_repr or raw change_message is copied.
    """
    import json

    raw_message = getattr(log_entry, "change_message", "") or ""
    try :
        payload = json.loads(raw_message) if isinstance(raw_message, str) else raw_message
    except (TypeError, ValueError, json.JSONDecodeError) :
        payload = []

    if isinstance(payload, dict) :
        payload = [payload]
    if not isinstance(payload, list) :
        return [], []

    labels = []
    for item in payload :
        if not isinstance(item, dict) :
            continue
        changed = item.get("changed")
        if not isinstance(changed, dict) :
            continue
        raw_fields = changed.get("fields", [])
        if not isinstance(raw_fields, (list, tuple)) :
            continue
        for value in raw_fields :
            label = str(value or "").strip()[:100]
            if label and label not in labels :
                labels.append(label)

    field_names = []
    if model_class is not None :
        try :
            model_fields = list(model_class._meta.get_fields())
        except Exception :
            model_fields = []
        for label in labels :
            normalized = label.casefold()
            matched = None
            for field in model_fields :
                candidates = {
                    str(getattr(field, "name", "") or "").casefold(),
                    str(getattr(field, "attname", "") or "").casefold(),
                    str(getattr(field, "verbose_name", "") or "").casefold(),
                }
                candidates.discard("")
                if normalized in candidates :
                    matched = str(getattr(field, "name", label))
                    break
            field_name = matched or label
            if field_name not in field_names :
                field_names.append(field_name)
    else :
        field_names = list(labels)

    return field_names, labels


def _record_admin_log_entry(instance) :
    """Mirror Django Admin activity, including changed field names only."""
    try :
        flag = int(instance.action_flag)
        action = {
            1 : "admin.object_added",
            2 : "admin.object_changed",
            3 : "admin.object_deleted",
        }.get(flag, "admin.object_action")
        content_type = getattr(instance, "content_type", None)
        model_class = content_type.model_class() if content_type else None
        target_app = model_class._meta.app_label if model_class else ""
        target_model = model_class._meta.object_name if model_class else ""
        context = dict(current_audit_context() or {})
        actor = getattr(instance, "user", None)
        if actor is not None and not context.get("actor_id") :
            context.update({
                "actor" : actor,
                "actor_id" : actor.pk,
                "actor_username" : actor.get_username(),
            })

        changed_fields, field_labels = _extract_admin_change_fields(instance, model_class)
        if not changed_fields :
            changed_fields = ["admin_action"]

        record_event(
            action,
            category = "admin_activity",
            result = AuditEvent.Result.SUCCESS,
            summary = "عملیات ثبت‌شده در Django Admin.",
            target_app = target_app,
            target_model = target_model,
            target_object_id = getattr(instance, "object_id", "") or "",
            target_label = f"{target_model or 'Object'} #{getattr(instance, 'object_id', '')}",
            changed_fields = changed_fields,
            # Django LogEntry has labels only. It does not retain old/new values.
            metadata = {
                "action_flag" : flag,
                "content_type_id" : getattr(instance, "content_type_id", None),
                "admin_field_labels" : field_labels,
                "field_values_available" : False,
            },
            context = context,
        )
    except Exception :
        logger.exception("Could not mirror Django Admin LogEntry")


def _register_admin_log_bridge() :
    try :
        log_entry_model = apps.get_model("admin", "LogEntry")
    except LookupError :
        return

    def bridge(sender, instance, created, **kwargs) :
        if created :
            _record_admin_log_entry(instance)

    post_save.connect(
        bridge,
        sender = log_entry_model,
        weak = False,
        dispatch_uid = "audit-django-admin-log-entry-bridge",
    )

    # Django Admin 5.2 uses bulk_create when one action logs several objects;
    # bulk_create deliberately bypasses model save signals. Wrap only this
    # manager method's multi-object return path so bulk admin actions are not
    # invisible to the central audit trail. Single-object actions still flow
    # through post_save above, avoiding duplicates.
    manager_class = type(log_entry_model._default_manager)
    if getattr(manager_class, "_hmdb_auditlog_wrapped", False) :
        return
    original_log_actions = manager_class.log_actions

    def audited_log_actions(manager, *args, **kwargs) :
        result = original_log_actions(manager, *args, **kwargs)
        if isinstance(result, list) and len(result) > 1 :
            for entry in result :
                _record_admin_log_entry(entry)
        return result

    audited_log_actions.__name__ = getattr(original_log_actions, "__name__", "log_actions")
    audited_log_actions.__doc__ = getattr(original_log_actions, "__doc__", None)
    manager_class.log_actions = audited_log_actions
    manager_class._hmdb_auditlog_wrapped = True


def _register_domain_event_bridges() :
    # Existing detailed histories remain authoritative. These mirrors make
    # their activity visible in the central audit search without copying text.
    candidates = (
        ("secretariat.DeliveryEvent", "secretariat.Delivery", "delivery"),
        ("secretariat.OnlineRequestEvent", "secretariat.OnlineRequest", "online_request"),
    )
    for event_label, target_label, relation_name in candidates :
        try :
            event_model = apps.get_model(event_label)
        except LookupError :
            continue

        def bridge(sender, instance, created, _relation=relation_name, _target=target_label, **kwargs) :
            if not created :
                return
            try :
                target_id = getattr(instance, f"{_relation}_id", None)
                event_type = getattr(instance, "event_type", "")
                actor = getattr(instance, "actor", None)
                context = dict(current_audit_context() or {})
                if actor is not None and not context.get("actor_id") :
                    context["actor"] = actor
                    context["actor_id"] = actor.pk
                    try :
                        context["actor_username"] = actor.get_username()
                    except Exception :
                        context["actor_username"] = str(actor.pk)
                if getattr(instance, "ip_address", None) :
                    context.setdefault("ip_address", str(instance.ip_address))
                    context.setdefault("ip_source", "domain_event")
                if getattr(instance, "user_agent", None) :
                    context.setdefault("user_agent", str(instance.user_agent))
                if not context.get("source") :
                    context["source"] = "system"
                record_event(
                    "domain." + _relation + ".event",
                    category = "workflow_history",
                    result = AuditEvent.Result.SUCCESS,
                    summary = "رویداد عملیاتی به دفتر وقایع مرکزی منعکس شد.",
                    target_app = _target.split(".")[0],
                    target_model = _target.split(".")[1],
                    target_object_id = target_id or "",
                    target_label = f"{_target.split('.')[1]} #{target_id or 'نامشخص'}",
                    metadata = {
                        "source_event_id" : instance.pk,
                        "source_event_type" : str(event_type)[:100],
                    },
                    context = context,
                )
            except Exception :
                logger.exception("Could not mirror domain event %s", sender._meta.label)

        post_save.connect(bridge, sender = event_model, weak = False, dispatch_uid = f"audit-bridge-{event_label}")


_register_tracked_models()
_register_permission_signals()
_register_admin_log_bridge()
_register_domain_event_bridges()

user_login_failed.connect(log_login_failed, weak = False, dispatch_uid = "audit-login-failed")
user_logged_in.connect(log_login_succeeded, weak = False, dispatch_uid = "audit-login-success")
user_logged_out.connect(log_logout, weak = False, dispatch_uid = "audit-logout")
