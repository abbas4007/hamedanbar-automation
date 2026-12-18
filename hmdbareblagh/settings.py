"""
Django settings for hmdbareblagh project.

Local development remains usable with the defaults below. Production secrets,
hosts and the shared Redis cache must be supplied through environment vars.
"""
from __future__ import annotations

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Load local .env; existing process environment variables take precedence.
_ENV_FILE = BASE_DIR / ".env"
if _ENV_FILE.is_file() :
    for _line in _ENV_FILE.read_text(encoding = "utf-8-sig").splitlines() :
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line :
            continue
        _name, _value = _line.split("=", 1)
        _name, _value = _name.strip(), _value.strip()
        if _name :
            os.environ.setdefault(_name, _value)


def _env_bool(name: str, default: bool = False) -> bool :
    value = os.environ.get(name)
    if value is None :
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_csv(name: str) -> list[str] :
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


# Security and environment ---------------------------------------------------
DEBUG = _env_bool("DJANGO_DEBUG", default = True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY :
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY in .env or the process environment.")
ALLOWED_HOSTS = _env_csv("DJANGO_ALLOWED_HOSTS")

if not DEBUG :
    if not os.environ.get("DJANGO_SECRET_KEY") :
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is false.")
    if not ALLOWED_HOSTS :
        raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain the production hostnames.")

# Application definition ----------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts.apps.AccountsConfig",
    "apps.members.apps.MembersConfig",
    "apps.organizations.apps.OrganizationsConfig",
    "apps.secretariat.apps.SecretariatConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "hmdbareblagh.urls"

TEMPLATES = [
    {
        "BACKEND" : "django.template.backends.django.DjangoTemplates",
        "DIRS" : [BASE_DIR / "templates"],
        "APP_DIRS" : True,
        "OPTIONS" : {
            "context_processors" : [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "hmdbareblagh.wsgi.application"

# Database ------------------------------------------------------------------
# SQLite remains the default for a fresh local checkout. PostgreSQL is opt-in
# through DB_ENGINE=postgresql; secrets are read only from the process/.env.
DB_ENGINE = os.environ.get("DB_ENGINE", "sqlite").strip().lower()

if DB_ENGINE in {"sqlite", "sqlite3"}:
    _sqlite_name = Path(
        os.environ.get("DB_SQLITE_PATH", str(BASE_DIR / "db.sqlite3")
    ).strip()).expanduser()
    if not _sqlite_name.is_absolute():
        _sqlite_name = (BASE_DIR / _sqlite_name).resolve()
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": _sqlite_name,
        }
    }
elif DB_ENGINE in {"postgres", "postgresql", "psql"}:
    _required_db_values = ("DB_NAME", "DB_USER", "DB_PASSWORD")
    _missing_db_values = [
        name for name in _required_db_values
        if not os.environ.get(name, "").strip()
    ]
    if _missing_db_values:
        raise ImproperlyConfigured(
            "PostgreSQL is selected but these settings are missing: "
            + ", ".join(_missing_db_values)
        )

    try:
        _db_port = int(os.environ.get("DB_PORT", "5432"))
        _db_connect_timeout = int(os.environ.get("DB_CONNECT_TIMEOUT", "10"))
        _db_conn_max_age = int(os.environ.get("DB_CONN_MAX_AGE", "60"))
    except ValueError as exc:
        raise ImproperlyConfigured(
            "DB_PORT, DB_CONNECT_TIMEOUT and DB_CONN_MAX_AGE must be integers."
        ) from exc

    if not 1 <= _db_port <= 65535:
        raise ImproperlyConfigured("DB_PORT must be between 1 and 65535.")
    if _db_connect_timeout < 1:
        raise ImproperlyConfigured("DB_CONNECT_TIMEOUT must be at least 1.")
    if _db_conn_max_age < 0:
        raise ImproperlyConfigured("DB_CONN_MAX_AGE cannot be negative.")

    _db_options = {
        "connect_timeout": _db_connect_timeout,
        "application_name": "hmdbareblagh",
    }
    _db_sslmode = os.environ.get("DB_SSLMODE", "").strip()
    if _db_sslmode:
        if _db_sslmode not in {
            "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
        }:
            raise ImproperlyConfigured("DB_SSLMODE is not a valid libpq sslmode.")
        _db_options["sslmode"] = _db_sslmode

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["DB_NAME"].strip(),
            "USER": os.environ["DB_USER"].strip(),
            "PASSWORD": os.environ["DB_PASSWORD"],
            "HOST": (os.environ.get("DB_HOST") or "127.0.0.1").strip(),
            "PORT": str(_db_port),
            "CONN_MAX_AGE": _db_conn_max_age,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": _db_options,
            "ATOMIC_REQUESTS": False,
        }
    }
else:
    raise ImproperlyConfigured(
        "DB_ENGINE must be sqlite or postgresql."
    )

# Password policy -----------------------------------------------------------
# Django's validators are applied by its password forms and by callers of
# validate_password(). set_password()/create_user() alone do not invoke them.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME" : "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME" : "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS" : {"min_length" : 12},
    },
    {"NAME" : "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME" : "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Session and cookie policy -------------------------------------------------
# With SAVE_EVERY_REQUEST, the 30-minute age is refreshed on activity and
# therefore acts as an inactivity timeout. Browser-close removes the cookie.
SESSION_COOKIE_AGE = 30 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG

CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG

# Basic response hardening. HSTS and forced HTTPS are intentionally not
# enabled here until the production reverse-proxy/HTTPS termination is verified.
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"

# Only enable this when the reverse proxy overwrites X-Forwarded-Proto and
# direct access to Gunicorn/Django is blocked.
if _env_bool("DJANGO_TRUST_PROXY_SSL", default = False) :
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Authentication rate-limit cache -----------------------------------------
# Step 9 uses Django's default cache. Local development uses process-local
# memory; production refuses to start without a shared Redis cache.
REDIS_CACHE_URL = os.environ.get("REDIS_CACHE_URL", "").strip()
if REDIS_CACHE_URL :
    CACHES = {
        "default" : {
            "BACKEND" : "django.core.cache.backends.redis.RedisCache",
            "LOCATION" : REDIS_CACHE_URL,
            "TIMEOUT" : 600,
        }
    }
else :
    if not DEBUG :
        raise ImproperlyConfigured(
            "REDIS_CACHE_URL must be configured in production for shared authentication rate limits."
        )
    CACHES = {
        "default" : {
            "BACKEND" : "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION" : "hmdbareblagh-local-cache",
            "TIMEOUT" : 600,
        }
    }

ACCOUNTS_TRUSTED_PROXY_IPS = _env_csv("ACCOUNTS_TRUSTED_PROXY_IPS")

# Internationalization ------------------------------------------------------
LANGUAGE_CODE = "fa"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True

# Static files --------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Email ---------------------------------------------------------------------
MAILERS = {
    "default" : {
        "BACKEND" : "django.core.mail.backends.console.EmailBackend",
    },
}

# Project settings ----------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
LAWYER_LOGIN_REDIRECT_URL = "/accounts/dashboard/"
GHASEDAK_API_KEY = os.environ.get("GHASEDAK_API_KEY", "").strip()
GHASEDAK_SENDER_NUMBER = os.environ.get("GHASEDAK_SENDER_NUMBER", "").strip()
GHASEDAK_OTP_TEMPLATE = os.environ.get("GHASEDAK_OTP_TEMPLATE", "").strip()
GHASEDAK_TIMEOUT = float(os.environ.get("GHASEDAK_TIMEOUT", "15"))
SMS_DELIVERY_MODE = os.environ.get("SMS_DELIVERY_MODE", "ghasedak").strip().lower()  # ghasedak | internal (DEBUG only)

# HMB_GHASEDAK_ADMIN_INBOX_SETTING_V3
# The admin inbox is a separate, DEBUG-only copy; it must not replace delivery.
SMS_ADMIN_INBOX_CAPTURE_ENABLED = (
    DEBUG
    and os.environ.get("SMS_ADMIN_INBOX_CAPTURE_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)
# Migrate the old inbox-only mode: when the admin inbox is enabled,
# send through Ghasedak and archive a short-lived copy separately.
if SMS_DELIVERY_MODE == "internal" and (not DEBUG or SMS_ADMIN_INBOX_CAPTURE_ENABLED):
    SMS_DELIVERY_MODE = "ghasedak"
OTP_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_single_sms"
# Preserve the existing development-console sender for staff password recovery.
STAFF_PASSWORD_RESET_SMS_BACKEND = "apps.accounts.sms_backends.send_ghasedak_staff_password_reset_sms"
STAFF_LOGIN_REDIRECT_URL = "secretariat:inbox"
LOGIN_URL = "/accounts/staff/login/"
SECRETARIAT_MAX_ATTACHMENT_SIZE = 20 * 1024 * 1024
SECRETARIAT_MAX_ATTACHMENTS_PER_UPLOAD = 10
SECRETARIAT_MAX_TOTAL_ATTACHMENT_SIZE = 50 * 1024 * 1024
CLAMAV_ENABLED = True
CLAMAV_REQUIRED = True

CLAMAV_HOST = "127.0.0.1"
CLAMAV_PORT = 3310

CLAMAV_CONNECT_TIMEOUT = 3.0
CLAMAV_READ_TIMEOUT = 120.0

CLAMAV_STREAM_CHUNK_SIZE = 64 * 1024
CLAMAV_STREAM_MAX_LENGTH = 24 * 1024 * 1024

# Keep temporary import uploads configurable so containers can mount a
# dedicated private volume outside the application/public media directories.
UPLOAD_QUARANTINE_ROOT = Path(
    os.environ.get(
        "UPLOAD_QUARANTINE_ROOT",
        str(BASE_DIR / "private_quarantine"),
    )
).expanduser()

# Antivirus policy: development vs production
if DEBUG :
    # Local development: keep structural validation, skip ClamAV.
    CLAMAV_ENABLED = False
    CLAMAV_REQUIRED = False
else :
    # Production: scanning is mandatory.
    CLAMAV_ENABLED = True
    CLAMAV_REQUIRED = True

# BEGIN HMDBAR DJANGO FILE LOGGING
# Lightweight first-party logging: no external service or extra dependency.
import os as _hmdb_logging_os
from pathlib import Path as _hmdb_logging_Path

_HMDB_LOG_DIR = _hmdb_logging_Path(
    _hmdb_logging_os.environ.get("DJANGO_LOG_DIR", str(BASE_DIR / "logs"))
).expanduser()
_HMDB_LOG_DIR.mkdir(parents = True, exist_ok = True)

LOGGING = {
    "version" : 1,
    "disable_existing_loggers" : False,
    "filters" : {
        "sensitive_data" : {"()" : "hmdbareblagh.logging_utils.SensitiveDataFilter"},
    },
    "formatters" : {
        "safe_verbose" : {
            "()" : "hmdbareblagh.logging_utils.SafeFormatter",
            "format" : "{asctime} {levelname} {name}: {message}",
            "style" : "{",
        },
    },
    "handlers" : {
        "console" : {
            "class" : "logging.StreamHandler",
            "level" : "INFO",
            "formatter" : "safe_verbose",
            "filters" : ["sensitive_data"],
        },
        "file" : {
            "class" : "logging.handlers.RotatingFileHandler",
            "level" : "INFO",
            "filename" : str(_HMDB_LOG_DIR / "django.log"),
            "maxBytes" : 10 * 1024 * 1024,
            "backupCount" : 5,
            "encoding" : "utf-8",
            "delay" : True,
            "formatter" : "safe_verbose",
            "filters" : ["sensitive_data"],
        },
    },
    "loggers" : {
        # Framework issues and application logs are persisted to the file.
        "django" : {
            "handlers" : ["console", "file"],
            "level" : "WARNING",
            "propagate" : False,
        },
        "django.request" : {
            "handlers" : ["console", "file"],
            "level" : "ERROR",
            "propagate" : False,
        },
        "django.security" : {
            "handlers" : ["console", "file"],
            "level" : "WARNING",
            "propagate" : False,
        },
        # Routine runserver access lines go to console, not the persistent file.
        "django.server" : {
            "handlers" : ["console"],
            "level" : "INFO",
            "propagate" : False,
        },
        # Existing loggers under apps.* (accounts, members, secretariat, etc.).
        "apps" : {
            "handlers" : ["console", "file"],
            "level" : "INFO",
            "propagate" : False,
        },
    },
    "root" : {
        "handlers" : ["console", "file"],
        "level" : "WARNING",
    },
}
# END HMDBAR DJANGO FILE LOGGING

# BEGIN HMDB AUDITLOG INSTALLATION V1
# The audit app is first-party and has no third-party dependencies.
INSTALLED_APPS = list(INSTALLED_APPS)
_AUDIT_APP = "apps.auditlog.apps.AuditlogConfig"
if _AUDIT_APP not in INSTALLED_APPS :
    INSTALLED_APPS.append(_AUDIT_APP)

# Added at the end so AuthenticationMiddleware has already populated request.user.
MIDDLEWARE = list(MIDDLEWARE)
_AUDIT_MIDDLEWARE = "apps.auditlog.middleware.AuditLogMiddleware"
if _AUDIT_MIDDLEWARE not in MIDDLEWARE :
    MIDDLEWARE.append(_AUDIT_MIDDLEWARE)

# Forwarded client IPs are trusted only when the direct peer is in this list.
AUDIT_TRUSTED_PROXY_CIDRS = list(globals().get("AUDIT_TRUSTED_PROXY_CIDRS", []))
AUDIT_LOG_HTTP_MUTATIONS = bool(globals().get("AUDIT_LOG_HTTP_MUTATIONS", True))
AUDIT_TRACK_READ_ACTIONS = bool(globals().get("AUDIT_TRACK_READ_ACTIONS", True))
# END HMDB AUDITLOG INSTALLATION V1
STAFF_PASSWORD_RESET_SMS_BACKEND = (
    "apps.accounts.sms_backends.send_ghasedak_staff_password_reset_sms"
)

# Celery ---------------------------------------------------------------------

CELERY_BROKER_URL = os.environ.get(
    "CELERY_BROKER_URL",
    "redis://127.0.0.1:6380/0",
).strip()

CELERY_TASK_IGNORE_RESULT = True
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"

CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = USE_TZ

CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BEAT_SCHEDULE = {
    **globals().get("CELERY_BEAT_SCHEDULE", {}),
    "dispatch-pending-online-request-tracking-sms" : {
        "task" : "apps.secretariat.dispatch_pending_online_request_tracking_sms",
        "schedule" : 60.0,
        "options" : {
            "expires" : 55,
        },
    },
    "dispatch-pending-online-request-rejection-sms" : {
        "task" : "apps.secretariat.dispatch_pending_online_request_rejection_sms",
        "schedule" : 60.0,
        "options" : {
            "expires" : 55,
        },
    },
    "dispatch-pending-online-request-returned-sms" : {
        "task" : "apps.secretariat.dispatch_pending_online_request_returned_sms",
        "schedule" : 60.0,
        "options" : {"expires" : 55},
    },
    "cleanup-expired-otp-codes" : {
        "task" : "apps.accounts.cleanup_expired_otp_codes",
        "schedule" : 86400.0,
    },
}


# HMB_PWA_SETTINGS_V1
WEBPUSH_VAPID_PUBLIC_KEY = os.environ.get("WEBPUSH_VAPID_PUBLIC_KEY", "").strip()
WEBPUSH_VAPID_PRIVATE_KEY_PATH = os.environ.get("WEBPUSH_VAPID_PRIVATE_KEY_PATH", str(BASE_DIR / ".secrets" / "webpush-vapid-private.pem")).strip()
WEBPUSH_VAPID_SUBJECT = os.environ.get("WEBPUSH_VAPID_SUBJECT", "").strip()
CELERY_BEAT_SCHEDULE.setdefault("dispatch-pending-webpush-outbox", {
    "task": "apps.secretariat.dispatch_pending_webpush_outbox",
    "schedule": 60.0,
    "options": {"expires": 55},
})
