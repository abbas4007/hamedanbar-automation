"""Production settings overlay. Place beside the existing settings.py.

The existing project settings remain the source of INSTALLED_APPS, middleware,
URL configuration, templates, authentication and domain-specific settings.
This module only overrides environment-specific deployment settings.
"""
from __future__ import annotations

# HMB_PRODUCTION_DEPLOY_OVERLAY_V2

import os
from pathlib import Path
from urllib.parse import quote

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F403


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value or value.startswith("REPLACE_WITH") or value.lower() in {"changeme", "change-me"}:
        raise ImproperlyConfigured(
            f"Environment variable {name} is missing or still contains a placeholder value."
        )
    return value


def _csv(name: str, *, required: bool = False) -> list[str]:
    raw = os.getenv(name, "").strip()
    values = [item.strip() for item in raw.split(",") if item.strip()]
    if required and not values:
        raise ImproperlyConfigured(f"Environment variable {name} must contain at least one value.")
    return values


DEBUG = False
SECRET_KEY = _required("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = _csv("DJANGO_ALLOWED_HOSTS", required=True)
CSRF_TRUSTED_ORIGINS = _csv("DJANGO_CSRF_TRUSTED_ORIGINS", required=True)
TIME_ZONE = os.getenv("DJANGO_TIME_ZONE", globals().get("TIME_ZONE", "Asia/Tehran")).strip()

# PostgreSQL is internal to the Compose network; it is not published to the host.
DATABASES = {
    **globals().get("DATABASES", {}),
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _required("POSTGRES_DB"),
        "USER": _required("POSTGRES_USER"),
        "PASSWORD": _required("POSTGRES_PASSWORD"),
        "HOST": os.getenv("POSTGRES_HOST", "db"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": int(os.getenv("POSTGRES_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"connect_timeout": int(os.getenv("POSTGRES_CONNECT_TIMEOUT", "5"))},
    }
}

# Redis backs the current account/OTP/password-reset rate limits. It is not
# used for user-facing page caching. Celery has a separate Redis service.
_cache_password = quote(_required("REDIS_CACHE_PASSWORD"), safe="")
_cache_url = f"redis://:{_cache_password}@redis-cache:6379/0"
CACHES = {
    **globals().get("CACHES", {}),
    # The current code uses this shared cache for OTP, login throttling and
    # password-reset counters only. No user-facing view response is page-cached.
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": _cache_url,
        "KEY_PREFIX": "hmdbareblagh-security",
        "TIMEOUT": 300,
        "OPTIONS": {
            "socket_connect_timeout": 5,
            "socket_timeout": 5,
            "health_check_interval": 30,
        },
    },
}

# No view/page-cache middleware is enabled. The current views are user-, unit-,
# permission-, workflow- or session-dependent.

# Remove accidental global page-cache middleware from the inherited settings.
# Dynamic, authenticated and permission-filtered responses are private/no-store.
_page_cache_middleware = {
    "django.middleware.cache.UpdateCacheMiddleware",
    "django.middleware.cache.FetchFromCacheMiddleware",
}
MIDDLEWARE = [
    item for item in globals().get("MIDDLEWARE", ())
    if item not in _page_cache_middleware
]
_cache_policy_middleware = "apps.cache_policy.PrivateDynamicResponseCachePolicy"
if _cache_policy_middleware not in MIDDLEWARE:
    MIDDLEWARE.append(_cache_policy_middleware)

_broker_password = quote(_required("REDIS_BROKER_PASSWORD"), safe="")
CELERY_BROKER_URL = f"redis://:{_broker_password}@redis-broker:6379/0"
CELERY_RESULT_BACKEND = f"redis://:{_broker_password}@redis-broker:6379/1"
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_IGNORE_RESULT = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Celery autodiscovery loads each app's tasks.py. These two project modules
# deliberately have different names, so register them explicitly.
_existing_celery_imports = tuple(globals().get("CELERY_IMPORTS", ()) or ())
CELERY_IMPORTS = tuple(dict.fromkeys((
    *_existing_celery_imports,
    "apps.secretariat.online_request_returned_sms_tasks",
    "apps.secretariat.pwa_tasks",
)))
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_ENABLE_UTC = True
CELERY_TIMEZONE = os.getenv("DJANGO_TIME_ZONE", globals().get("TIME_ZONE", "Asia/Tehran"))
_existing_beat_schedule = dict(globals().get("CELERY_BEAT_SCHEDULE", {}) or {})
CELERY_BEAT_SCHEDULE = {
    **_existing_beat_schedule,
    "dispatch-online-request-tracking-sms": {
        "task": "apps.secretariat.dispatch_pending_online_request_tracking_sms",
        "schedule": 120.0,
    },
    "dispatch-online-request-rejection-sms": {
        "task": "apps.secretariat.dispatch_pending_online_request_rejection_sms",
        "schedule": 120.0,
    },
    "dispatch-online-request-returned-sms": {
        "task": "apps.secretariat.dispatch_pending_online_request_returned_sms",
        "schedule": 120.0,
    },
    "dispatch-webpush-outbox": {
        "task": "apps.secretariat.dispatch_pending_webpush_outbox",
        "schedule": 120.0,
    },
    "cleanup-expired-otp-codes": {
        "task": "apps.accounts.cleanup_expired_otp_codes",
        "schedule": crontab(hour=3, minute=0),
    },
}

# Private uploads are stored as ZIP at rest only when DEFLATE materially reduces
# their size. Logical FileField names and downloads remain the original files.
# The storage implementation defaults to False in development settings.
PRIVATE_MEDIA_ZIP_AT_REST = os.getenv("PRIVATE_MEDIA_ZIP_AT_REST", "1").strip().lower() in {"1", "true", "yes", "on"}

# Persistent, private volumes. The project storage classes require PRIVATE_MEDIA_ROOT
# to be outside BASE_DIR and outside MEDIA_ROOT.
STATIC_URL = "/static/"
STATIC_ROOT = Path("/app/staticfiles")
MEDIA_URL = "/media/"
MEDIA_ROOT = Path("/app/media")
PRIVATE_MEDIA_ROOT = Path(os.getenv("PRIVATE_MEDIA_ROOT", "/srv/private_media")).resolve()
WEBPUSH_VAPID_PRIVATE_KEY_PATH = os.getenv(
    "WEBPUSH_VAPID_PRIVATE_KEY_PATH", "/run/secrets/webpush_vapid_private_key"
).strip()
WEBPUSH_VAPID_PUBLIC_KEY = os.getenv("WEBPUSH_VAPID_PUBLIC_KEY", "").strip()
WEBPUSH_VAPID_SUBJECT = os.getenv("WEBPUSH_VAPID_SUBJECT", "").strip()

# Antivirus scanning is intentionally disabled in this deployment: no ClamAV
# container, daemon connection or startup dependency is required. Structural
# validation (size, extension, signatures, image/PDF/Office parsing) remains on.
CLAMAV_ENABLED = False
CLAMAV_REQUIRED = False

# Nginx is the only published entry point. Its fixed Docker IP is the only
# source allowed to supply the client-IP forwarding headers used by the app.
_nginx_proxy_cidr = os.getenv("NGINX_PROXY_CIDR", "172.30.250.10/32")
ACCOUNTS_TRUSTED_PROXY_IPS = [_nginx_proxy_cidr]
AUDIT_TRUSTED_PROXY_CIDRS = [_nginx_proxy_cidr]

# TLS terminates at Nginx. Nginx overwrites X-Forwarded-Proto and the app port
# is not published, so arbitrary Internet clients cannot spoof this header.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = False
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "31536000"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
