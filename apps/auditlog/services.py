from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import re
import sys
from pathlib import PurePosixPath
from typing import Any

from django.apps import apps
from django.conf import settings
from django.db import transaction

from .context import current_audit_context
from .models import AuditEvent

logger = logging.getLogger("apps.auditlog")
_MOBILE_RE = re.compile(r"(?<!\d)(?:(?:\+|00)?98|0)?9\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"(?i)(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])")
_SECRET_RE = re.compile(
    r"(?i)(password|passwd|token|secret|otp|authorization|cookie|national_code|"
    r"mobile|phone|email|body|subject|description|content|message)(\s*[:=]\s*)[^,;]+"
)


def _clean_text(value: Any, limit: int = 300) -> str:
    text = str(value or "")
    text = _SECRET_RE.sub(r"\1\2[REDACTED]", text)
    text = _MOBILE_RE.sub("[REDACTED_MOBILE]", text)
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    return text[:limit]


def _source_default() -> str:
    if len(sys.argv) > 1 and sys.argv[1] in {
        "migrate", "makemigrations", "collectstatic", "shell", "test", "loaddata", "dumpdata"
    }:
        return "management_command"
    return "system"


def _context_data() -> dict[str, Any]:
    return current_audit_context() or {}


def _actor_snapshot(context: dict[str, Any]) -> tuple[Any, str, str]:
    actor = context.get("actor")
    actor_id = context.get("actor_id") or getattr(actor, "pk", None)
    username = context.get("actor_username", "")
    if actor and not username:
        try:
            username = actor.get_username()
        except Exception:
            username = str(actor_id or "")
    return actor_id, str(actor_id or "")[:64], _clean_text(username, 150)


# HMDB_AUDITLOG_RECURSIVE_REDACTION_V1
_SENSITIVE_AUDIT_KEY_SUFFIXES = frozenset({
    "password", "passwd", "pwd", "token", "accesstoken", "refreshtoken",
    "secret", "secretkey", "otp", "verificationcode", "authorization",
    "cookie", "setcookie", "nationalcode", "nationalid", "nid",
    "mobile", "mobilenumber", "phone", "phonenumber", "email",
    "emailaddress", "body", "requestbody", "responsebody", "subject",
    "description", "content", "message", "address", "postalcode",
    "iban", "bankaccount", "cardnumber", "birthdate", "dateofbirth",
})


def _is_sensitive_audit_key(key: Any) -> bool:
    """Match sensitive field names after normalizing snake/camel/kebab case."""
    normalized = re.sub(r"[^a-z0-9]", "", str(key).casefold())
    if not normalized:
        return False
    return any(
        normalized == suffix or normalized.endswith(suffix)
        or normalized.startswith(suffix)
        for suffix in _SENSITIVE_AUDIT_KEY_SUFFIXES
    )


def _json_safe(value: Any, *, key: Any = None) -> Any:
    """Convert values to JSON primitives while redacting sensitive keys recursively."""
    if key is not None and _is_sensitive_audit_key(key):
        return None if value is None else "[REDACTED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clean_text(value, 500)
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            return _clean_text(value)
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in list(value)[:100]]
    if isinstance(value, dict):
        return {
            str(item_key)[:80]: _json_safe(item_value, key=item_key)
            for item_key, item_value in list(value.items())[:100]
        }
    return _clean_text(value, 300)

def record_event(
    action: str,
    *,
    category: str = "activity",
    result: str = AuditEvent.Result.INFO,
    summary: str = "",
    target_app: str = "",
    target_model: str = "",
    target_object_id: Any = "",
    target_label: str = "",
    changed_fields: list[str] | tuple[str, ...] | None = None,
    changes: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> AuditEvent | None:
    """Persist a minimal, redacted audit event. Never let auditing break a business request."""
    ctx = context if context is not None else _context_data()
    actor_id, actor_id_snapshot, username = _actor_snapshot(ctx)
    request_id = ctx.get("request_id")
    try:
        # A savepoint isolates a logging failure from the surrounding business
        # transaction when the audit table is unavailable or a write is rejected.
        with transaction.atomic():
            event = AuditEvent.objects.create(
                actor_id=actor_id,
                actor_id_snapshot=actor_id_snapshot,
                actor_username_snapshot=username,
                action=_clean_text(action, 100),
                category=_clean_text(category, 40),
                result=result,
                summary=_clean_text(summary, 300),
                target_app=_clean_text(target_app, 80),
                target_model=_clean_text(target_model, 100),
                target_object_id=_clean_text(target_object_id, 100),
                target_label=_clean_text(target_label, 200),
                ip_address=ctx.get("ip_address"),
                ip_source=_clean_text(ctx.get("ip_source", ""), 24),
                user_agent=_clean_text(ctx.get("user_agent", ""), 500),
                http_method=_clean_text(ctx.get("method", ""), 10),
                route_name=_clean_text(ctx.get("route", ""), 180),
                request_path=_clean_text(ctx.get("path", ""), 500),
                request_id=request_id,
                source=_clean_text(ctx.get("source") or _source_default(), 24),
                changed_fields=[_clean_text(item, 100) for item in (changed_fields or [])[:100]],
                changes=_json_safe(changes or {}),
                metadata=_json_safe(metadata or {}),
            )
        return event
    except Exception:
        logger.exception("Failed to persist audit event action=%s", action)
        return None


def get_client_ip(request) -> tuple[str | None, str]:
    """Use REMOTE_ADDR unless the directly connected proxy is explicitly trusted."""
    remote = (request.META.get("REMOTE_ADDR") or "").strip()
    try:
        remote_ip = ipaddress.ip_address(remote)
    except ValueError:
        return None, "unknown"

    trusted_values = getattr(settings, "AUDIT_TRUSTED_PROXY_CIDRS", ()) or ()
    trusted_networks = []
    for raw in trusted_values:
        try:
            trusted_networks.append(ipaddress.ip_network(str(raw), strict=False))
        except ValueError:
            logger.warning("Ignoring invalid AUDIT_TRUSTED_PROXY_CIDRS entry")

    if not any(remote_ip in network for network in trusted_networks):
        return str(remote_ip), "remote_addr"

    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    chain = []
    for item in forwarded.split(","):
        try:
            chain.append(ipaddress.ip_address(item.strip()))
        except ValueError:
            continue
    if not chain:
        return str(remote_ip), "trusted_proxy_remote_addr"

    # Walk from the trusted proxy toward the originating client. Ignore only
    # addresses belonging to explicitly trusted proxy ranges.
    for candidate in reversed(chain):
        if not any(candidate in network for network in trusted_networks):
            return str(candidate), "trusted_x_forwarded_for"
    return str(chain[0]), "trusted_x_forwarded_for"


def _profile_for_user_id(user_id):
    try:
        model = apps.get_model("members", "MemberProfile")
        return model._base_manager.filter(user_id=user_id).only("pk", "user_id", "profile_photo").first()
    except Exception:
        return None


def note_profile_photo_storage_write(stored_name: str) -> None:
    _note_profile_photo_storage_change(stored_name, operation="write")


def note_profile_photo_storage_delete(stored_name: str) -> None:
    _note_profile_photo_storage_change(stored_name, operation="delete")


def _note_profile_photo_storage_change(stored_name: str, *, operation: str) -> None:
    path = PurePosixPath(str(stored_name or "").replace("\\", "/"))
    if len(path.parts) < 3 or path.parts[0] != "member-profiles" or not path.parts[1].isdigit():
        return
    user_id = path.parts[1]
    item = {
        "operation": operation,
        "user_id": user_id,
        "filename": path.name[:180],
    }
    ctx = current_audit_context()
    if ctx is not None:
        ctx.setdefault("pending_photo_files", []).append(item)
        return

    # Management commands have no HTTP actor/IP. Record the storage operation
    # as a system/command event instead of guessing who initiated it.
    record_event(
        "profile_photo.storage_" + operation,
        category="member_profile",
        result=AuditEvent.Result.PARTIAL,
        summary="ذخیره یا حذف فایل عکس پروفایل خارج از درخواست وب؛ انتساب کاربر انجام‌دهنده در دسترس نیست.",
        target_app="members",
        target_model="MemberProfile",
        target_object_id="",
        metadata={"member_user_id": user_id, "filename": path.name, "storage_operation": operation},
    )


def consume_pending_profile_photo(user_id, filename: str | None = None) -> bool:
    ctx = current_audit_context()
    if not ctx:
        return False
    pending = ctx.get("pending_photo_files", [])
    for index, item in enumerate(pending):
        if str(item.get("user_id")) == str(user_id) and (
            not filename or item.get("filename") == PurePosixPath(str(filename)).name
        ):
            pending.pop(index)
            return True
    return False


def flush_pending_profile_photo_events(context: dict[str, Any] | None = None) -> None:
    ctx = context if context is not None else current_audit_context()
    if not ctx:
        return
    pending = list(ctx.get("pending_photo_files", []))
    ctx.get("pending_photo_files", []).clear()
    for item in pending:
        profile = _profile_for_user_id(item["user_id"])
        current_name = getattr(getattr(profile, "profile_photo", None), "name", "") if profile else ""
        operation = item["operation"]
        if operation == "write":
            assigned = bool(current_name and PurePosixPath(current_name).name == item["filename"])
            action = "profile_photo.uploaded" if assigned else "profile_photo.storage_saved_unassigned"
            result = AuditEvent.Result.SUCCESS if assigned else AuditEvent.Result.PARTIAL
            summary = "عکس پروفایل به پرونده عضو متصل شد." if assigned else "فایل عکس ذخیره شد اما اتصال آن به پرونده عضو تأیید نشد."
        else:
            action = "profile_photo.file_deleted"
            result = AuditEvent.Result.SUCCESS
            summary = "فایل عکس پروفایل از فضای ذخیره‌سازی حذف شد."
        record_event(
            action,
            category="member_profile",
            result=result,
            summary=summary,
            target_app="members",
            target_model="MemberProfile",
            target_object_id=getattr(profile, "pk", "") or "",
            target_label=f"پرونده عضو #{getattr(profile, 'pk', 'نامشخص')}",
            changed_fields=["profile_photo"],
            changes={"profile_photo": {"file": item["filename"]}},
            metadata={
                "member_user_id": item["user_id"],
                "storage_operation": operation,
                "database_current_file": PurePosixPath(current_name).name if current_name else "",
                "assignment_confirmed": action == "profile_photo.uploaded",
            },
            context=ctx,
        )


def _safe_identifier_fingerprint(value: str) -> str:
    # Keyed HMAC prevents a database reader from dictionary-attacking phone
    # numbers/usernames as they could with a plain SHA-256 hash.
    secret = str(settings.SECRET_KEY).encode("utf-8", "ignore")
    normalized = value.strip().casefold().encode("utf-8", "ignore")
    return hmac.new(secret, normalized, hashlib.sha256).hexdigest()[:20]


def _context_for_auth_signal(request=None, user=None) -> dict[str, Any]:
    context = dict(current_audit_context() or getattr(request, "_audit_context", {}) or {})
    if user is not None:
        context.update({
            "actor": user,
            "actor_id": user.pk,
            "actor_username": user.get_username(),
        })
    return context


def log_login_failed(request=None, credentials=None, **kwargs) -> None:
    metadata = {}
    if isinstance(credentials, dict):
        candidate = credentials.get("username") or credentials.get("mobile") or ""
        if candidate:
            metadata["identifier_fingerprint"] = _safe_identifier_fingerprint(str(candidate))
    record_event(
        "security.login_failed",
        category="authentication",
        result=AuditEvent.Result.FAILURE,
        summary="تلاش ناموفق برای ورود؛ هیچ رمز یا کد یک‌بارمصرفی ذخیره نشده است.",
        metadata=metadata,
        context=_context_for_auth_signal(request=request),
    )


def log_login_succeeded(sender, request, user, **kwargs) -> None:
    record_event(
        "security.login_succeeded",
        category="authentication",
        result=AuditEvent.Result.SUCCESS,
        summary="ورود موفق کاربر.",
        target_app=user._meta.app_label,
        target_model=user._meta.object_name,
        target_object_id=user.pk,
        target_label=f"حساب کاربری #{user.pk}",
        context=_context_for_auth_signal(request=request, user=user),
    )


def log_logout(sender, request, user, **kwargs) -> None:
    if user is None:
        return
    record_event(
        "security.logout",
        category="authentication",
        result=AuditEvent.Result.SUCCESS,
        summary="خروج کاربر.",
        target_app=user._meta.app_label,
        target_model=user._meta.object_name,
        target_object_id=user.pk,
        target_label=f"حساب کاربری #{user.pk}",
        context=_context_for_auth_signal(request=request, user=user),
    )


def record_bulk_activity(
    action: str, *, actor=None, ip_address: str | None = None,
    target_app: str = "", target_model: str = "", target_object_id: Any = "",
    summary: str = "", changed_fields=None, changes=None, metadata=None,
):
    """Explicit hook for bulk updates that bypass Django model save signals.

    Never pass request bodies, letter contents, passwords, OTPs or raw personal
    identifiers. Invoke inside audit_context(actor=..., ip_address=...) when
    the initiating user and request metadata are available.
    """
    context = dict(current_audit_context() or {})
    if actor is not None:
        context["actor"] = actor
        context["actor_id"] = actor.pk
        try:
            context["actor_username"] = actor.get_username()
        except Exception:
            context["actor_username"] = str(actor.pk)
    if ip_address and not context.get("ip_address"):
        context["ip_address"] = ip_address
        context["ip_source"] = "explicit"
    return record_event(
        action, category="bulk_operation", result=AuditEvent.Result.SUCCESS,
        summary=summary, target_app=target_app, target_model=target_model,
        target_object_id=target_object_id, changed_fields=changed_fields,
        changes=changes, metadata=metadata, context=context,
    )
