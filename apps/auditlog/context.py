from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator


_CURRENT_AUDIT_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar(
    "hmdb_audit_context", default=None
)


def current_audit_context() -> dict[str, Any] | None:
    return _CURRENT_AUDIT_CONTEXT.get()


def bind_audit_context(context: dict[str, Any]):
    """Bind request/actor metadata for the current execution context."""
    return _CURRENT_AUDIT_CONTEXT.set(context)


def reset_audit_context(token) -> None:
    _CURRENT_AUDIT_CONTEXT.reset(token)


@contextmanager
def audit_context(
    *,
    actor=None,
    ip_address: str | None = None,
    user_agent: str = "",
    source: str = "system",
    route: str = "",
    method: str = "",
    path: str = "",
    request_id: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Explicit context for management jobs/imports that have a known actor."""
    context: dict[str, Any] = {
        "actor": actor,
        "actor_id": getattr(actor, "pk", None),
        "actor_username": _username(actor),
        "ip_address": ip_address,
        "user_agent": user_agent[:500],
        "source": source,
        "route": route,
        "method": method,
        "path": path[:500],
        "request_id": request_id,
        "pending_photo_files": [],
    }
    token = bind_audit_context(context)
    try:
        yield context
    finally:
        reset_audit_context(token)


def _username(user) -> str:
    if not user or not getattr(user, "is_authenticated", False):
        return ""
    try:
        return str(user.get_username())[:150]
    except Exception:
        return str(getattr(user, "pk", ""))[:150]
