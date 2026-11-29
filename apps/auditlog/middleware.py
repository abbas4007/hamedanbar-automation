from __future__ import annotations

import logging
import uuid

from django.conf import settings
from django.utils.deprecation import MiddlewareMixin

from .context import bind_audit_context, reset_audit_context
from .models import AuditEvent
from .services import (
    flush_pending_profile_photo_events,
    get_client_ip,
    record_event,
)

logger = logging.getLogger("apps.auditlog")


class AuditLogMiddleware(MiddlewareMixin):
    """Bind actor/IP context and record high-value HTTP activity without bodies."""

    def process_request(self, request):
        user = getattr(request, "user", None)
        authenticated = bool(user and getattr(user, "is_authenticated", False))
        ip_address, ip_source = get_client_ip(request)
        try:
            route = request.resolver_match.view_name if request.resolver_match else ""
        except Exception:
            route = ""
        context = {
            "actor": user if authenticated else None,
            "actor_id": getattr(user, "pk", None) if authenticated else None,
            "actor_username": _username(user) if authenticated else "",
            "ip_address": ip_address,
            "ip_source": ip_source,
            "user_agent": request.META.get("HTTP_USER_AGENT", "")[:500],
            "source": "web",
            "route": route or "",
            "method": request.method,
            # Never store query strings, POST bodies, cookies or authorization headers.
            "path": request.path_info[:500],
            "request_id": uuid.uuid4(),
            "pending_photo_files": [],
        }
        request.audit_request_id = context["request_id"]
        request._audit_context = context
        request._audit_context_token = bind_audit_context(context)
        return None

    # HMDB_AUDITLOG_ROUTE_AND_LOCALTIME_V1
    def process_view(self, request, view_func, view_args, view_kwargs):
        """Capture the resolved URL name before the view performs mutations."""
        context = getattr(request, "_audit_context", None)
        if context is not None:
            route = _audit_route_name(
                getattr(request, "resolver_match", None), view_func
            )
            if route:
                context["route"] = route
        return None

    def process_response(self, request, response):
        context = getattr(request, "_audit_context", None)
        try:
            if context:
                match = getattr(request, "resolver_match", None)
                route = _audit_route_name(match)
                if route:
                    context["route"] = route
                flush_pending_profile_photo_events(context)
                _record_response_activity(request, response, context)
        except Exception:
            # Audit failures must never turn an otherwise valid business response into 500.
            logger.exception("Failed to finalize request audit context")
        finally:
            token = getattr(request, "_audit_context_token", None)
            if token is not None:
                reset_audit_context(token)
                request._audit_context_token = None
        return response

    def process_exception(self, request, exception):
        context = getattr(request, "_audit_context", None)
        record_event(
            "http.unhandled_exception",
            category="system_error",
            result=AuditEvent.Result.FAILURE,
            summary="خطای کنترل‌نشده هنگام پردازش درخواست.",
            metadata={
                "exception_class": type(exception).__name__,
                "exception_module": type(exception).__module__,
            },
            context=context,
        )
        return None


# HMDB_AUDITLOG_ROUTE_NAME_FALLBACK_V2
def _audit_route_name(match, view_func=None) -> str:
    """Return a URL name when available, otherwise the fully qualified view."""
    if match is not None:
        # ResolverMatch.view_name falls back to lookup_str when url_name is None.
        # That lookup string uses __name__ and loses nested/class context, so only
        # treat view_name as a route name when Django has a real url_name.
        url_name = getattr(match, "url_name", None)
        if url_name:
            named_route = getattr(match, "view_name", None)
            if named_route:
                return str(named_route)[:180]
            namespaces = getattr(match, "namespaces", ()) or ()
            parts = [str(item) for item in namespaces if item]
            parts.append(str(url_name))
            return ":".join(parts)[:180]
        view_func = getattr(match, "func", None) or view_func

    if view_func is None:
        return ""

    module = str(getattr(view_func, "__module__", "") or "")
    name = str(
        getattr(view_func, "__qualname__", "")
        or getattr(view_func, "__name__", "")
        or ""
    )
    identifier = f"{module}.{name}" if module and name else (name or module)
    return identifier[:180]




def _username(user) -> str:
    try:
        return str(user.get_username())[:150]
    except Exception:
        return str(getattr(user, "pk", ""))[:150]


# HMDB_AUDITLOG_AUTH_ROUTE_FILTER_V1
def _is_authentication_endpoint(route: str, path: str) -> bool:
    """Return True for login/logout endpoints handled by Django auth signals.

    Authentication signals create the precise security.login_succeeded,
    security.login_failed and security.logout events. These endpoints must not
    also create a generic http.mutation_request event.
    """
    route_leaf = str(route or "").strip().lower().rsplit(":", 1)[-1]
    route_leaf = route_leaf.replace("-", "_")
    route_tokens = {part for part in route_leaf.split("_") if part}
    if route_tokens.intersection({"login", "logout", "signin", "signout"}):
        return True

    path_segments = {
        part.strip().lower().replace("_", "-")
        for part in str(path or "").split("/")
        if part.strip()
    }
    return bool(path_segments.intersection({
        "login", "logout", "sign-in", "sign-out", "signin", "signout",
    }))


def _record_response_activity(request, response, context):
    status = int(getattr(response, "status_code", 0) or 0)
    method = request.method.upper()
    route = context.get("route", "") or ""
    path = request.path_info.lower()

    if status == 403:
        record_event(
            "http.forbidden_response",
            category="security",
            result=AuditEvent.Result.FAILURE,
            summary="درخواست با پاسخ ۴۰۳ رد شد؛ جزئیات بدنه درخواست ذخیره نشده است.",
            metadata={"status_code": status},
            context=context,
        )
    elif status >= 500:
        record_event(
            "http.server_error",
            category="system_error",
            result=AuditEvent.Result.FAILURE,
            summary="درخواست با پاسخ خطای سمت سرور پایان یافت.",
            metadata={"status_code": status},
            context=context,
        )

    is_authentication_endpoint = _is_authentication_endpoint(route, path)
    if (
        getattr(settings, "AUDIT_LOG_HTTP_MUTATIONS", True)
        and method in {"POST", "PUT", "PATCH", "DELETE"}
        and not is_authentication_endpoint
    ):
        record_event(
            "http.mutation_request",
            category="http_activity",
            result=AuditEvent.Result.SUCCESS if status < 400 else AuditEvent.Result.FAILURE,
            summary="درخواست تغییردهنده به سامانه؛ جزئیات داده ارسالی عمداً ذخیره نشده است.",
            metadata={"status_code": status},
            context=context,
        )
    elif (
        not is_authentication_endpoint
        and getattr(settings, "AUDIT_TRACK_READ_ACTIONS", True)
        and method == "GET"
    ):
        access_terms = (
            "download", "attachment", "export", "preview", "profile-photo",
            "profile_photo", "photo", "document-file",
        )
        if any(term in path or term in route.lower() for term in access_terms):
            record_event(
                "data.sensitive_read",
                category="data_access",
                result=AuditEvent.Result.SUCCESS if status < 400 else AuditEvent.Result.FAILURE,
                summary="دسترسی به مسیر مشاهده/دریافت فایل یا خروجی حساس.",
                metadata={"status_code": status},
                context=context,
            )
