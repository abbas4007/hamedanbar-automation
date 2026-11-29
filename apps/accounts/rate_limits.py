"""Cache-backed request throttling for account authentication endpoints.

The counters use Django's shared cache API. Production deployments with more
than one application worker MUST configure this cache alias to use a shared
backend such as Redis; LocMemCache is only suitable for local development.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import unicodedata
from dataclasses import dataclass
from typing import Iterable

from django.conf import settings
from django.core.cache import cache


DEFAULT_RATE_LIMITS = {
    # Maximum requests in a fixed window. The next request is rejected.
    "staff_login_ip": (20, 15 * 60),
    "staff_login_identity_ip": (5, 15 * 60),
    "lawyer_otp_issue_ip": (30, 10 * 60),
    "lawyer_otp_verify_ip": (20, 10 * 60),
}

_CACHE_KEY_PREFIX = "accounts:auth-rate-limit:v1"


class RateLimitBackendUnavailable(RuntimeError):
    """Raised when the configured cache cannot safely enforce a limit."""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int = 0


def _valid_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _is_trusted_proxy(remote_ip: str, configured: Iterable[str]) -> bool:
    try:
        address = ipaddress.ip_address(remote_ip)
    except ValueError:
        return False

    for item in configured:
        try:
            if address in ipaddress.ip_network(str(item), strict=False):
                return True
        except ValueError:
            # An invalid entry must never make a proxy trusted.
            continue
    return False


def get_client_ip(request) -> str:
    """Resolve the client IP without trusting arbitrary forwarded headers.

    X-Real-IP is accepted only when REMOTE_ADDR belongs to an explicit,
    operator-configured trusted proxy network. X-Forwarded-For is deliberately
    ignored because clients can supply it unless every proxy hop is configured.
    """
    remote_ip = _valid_ip(request.META.get("REMOTE_ADDR"))
    if remote_ip is None:
        return "unknown"

    trusted_proxies = getattr(settings, "ACCOUNTS_TRUSTED_PROXY_IPS", ()) or ()
    if _is_trusted_proxy(remote_ip, trusted_proxies):
        forwarded_ip = _valid_ip(request.META.get("HTTP_X_REAL_IP"))
        if forwarded_ip:
            return forwarded_ip

    return remote_ip


def _digest(value: str) -> str:
    secret = str(getattr(settings, "SECRET_KEY", "") or "accounts-rate-limit-dev-key")
    return hmac.new(
        secret.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _cache_key(bucket: str, identity: str) -> str:
    digest = _digest(f"{bucket}\0{identity}")
    return f"{_CACHE_KEY_PREFIX}:{bucket}:{digest}"


def _configured_limit(name: str) -> tuple[int, int]:
    configured = getattr(settings, "ACCOUNTS_RATE_LIMITS", {}) or {}
    value = configured.get(name, DEFAULT_RATE_LIMITS[name])
    try:
        limit, window = int(value[0]), int(value[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError(f"Invalid ACCOUNTS_RATE_LIMITS entry: {name}") from exc
    if limit < 1 or window < 1:
        raise ValueError(f"Invalid ACCOUNTS_RATE_LIMITS entry: {name}")
    return limit, window


def _increment_counter(key: str, *, window: int) -> int:
    """Atomically create/increment a cache counter with a fixed expiry window."""
    try:
        if cache.add(key, 1, timeout=window):
            return 1

        try:
            return int(cache.incr(key))
        except ValueError:
            # The key may have expired between add() and incr(). Recreate it.
            if cache.add(key, 1, timeout=window):
                return 1
            return int(cache.incr(key))
    except Exception as exc:
        # Fail closed: silently bypassing the limiter when Redis/cache is down
        # would turn a backend outage into an authentication weakness.
        raise RateLimitBackendUnavailable from exc


def _consume_bucket(
    *,
    bucket: str,
    identity: str,
    limit_name: str,
) -> RateLimitDecision:
    limit, window = _configured_limit(limit_name)
    key = _cache_key(bucket, identity)
    count = _increment_counter(key, window=window)
    return RateLimitDecision(
        allowed=count <= limit,
        retry_after=0 if count <= limit else window,
    )


def _combine(decisions: Iterable[RateLimitDecision]) -> RateLimitDecision:
    decisions = tuple(decisions)
    blocked = [decision for decision in decisions if not decision.allowed]
    if not blocked:
        return RateLimitDecision(allowed=True)
    return RateLimitDecision(
        allowed=False,
        retry_after=max(decision.retry_after for decision in blocked),
    )


def check_staff_login(request, username: str) -> RateLimitDecision:
    """Throttle staff password attempts by IP and by IP+username.

    The username component is HMACed before it becomes part of the cache key;
    no raw username or password is stored in cache.
    """
    client_ip = get_client_ip(request)
    decisions = [
        _consume_bucket(
            bucket="staff-login-ip",
            identity=client_ip,
            limit_name="staff_login_ip",
        )
    ]

    normalized_username = unicodedata.normalize("NFKC", username or "").strip().casefold()
    if normalized_username:
        decisions.append(
            _consume_bucket(
                bucket="staff-login-identity-ip",
                identity=f"{client_ip}\0{normalized_username[:150]}",
                limit_name="staff_login_identity_ip",
            )
        )

    return _combine(decisions)


def clear_staff_login_identity(request, username: str) -> None:
    """Clear the per-IP+username counter after a successful staff login."""
    normalized_username = unicodedata.normalize("NFKC", username or "").strip().casefold()
    if not normalized_username:
        return
    key = _cache_key(
        "staff-login-identity-ip",
        f"{get_client_ip(request)}\0{normalized_username[:150]}",
    )
    try:
        cache.delete(key)
    except Exception as exc:
        # Clearing a counter is best-effort; the authentication decision has
        # already succeeded and the separate IP-wide counter remains active.
        raise RateLimitBackendUnavailable from exc


def check_lawyer_otp_issue(request) -> RateLimitDecision:
    """One IP budget shared by initial OTP requests and resend requests."""
    return _consume_bucket(
        bucket="lawyer-otp-issue-ip",
        identity=get_client_ip(request),
        limit_name="lawyer_otp_issue_ip",
    )


def check_lawyer_otp_verify(request) -> RateLimitDecision:
    """IP-level OTP verification budget, in addition to per-code attempts."""
    return _consume_bucket(
        bucket="lawyer-otp-verify-ip",
        identity=get_client_ip(request),
        limit_name="lawyer_otp_verify_ip",
    )
