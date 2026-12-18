#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
if [[ -e .env.staging ]]; then
  echo "Refusing to overwrite existing .env.staging" >&2
  exit 1
fi

umask 077
python3 - <<'PY'
from pathlib import Path
from secrets import token_urlsafe
import os

values = {
    "DJANGO_SECRET_KEY": token_urlsafe(64),
    "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1",
    "DJANGO_CSRF_TRUSTED_ORIGINS": "http://localhost,http://127.0.0.1",
    "DJANGO_TIME_ZONE": "Asia/Tehran",
    "GHASEDAK_API_KEY": "",
    "GHASEDAK_SENDER_NUMBER": "",
    "GHASEDAK_TIMEOUT": "15",
    "DJANGO_HSTS_SECONDS": "0",
    "POSTGRES_DB": "hmdbareblagh_staging",
    "POSTGRES_USER": "hmdbareblagh_staging",
    "POSTGRES_PASSWORD": token_urlsafe(48),
    "REDIS_CACHE_PASSWORD": token_urlsafe(48),
    "REDIS_BROKER_PASSWORD": token_urlsafe(48),
    "WEBPUSH_VAPID_PUBLIC_KEY": "",
    "WEBPUSH_VAPID_SUBJECT": "",
    "PRIVATE_MEDIA_ZIP_AT_REST": "1",
    "POSTGRES_CONN_MAX_AGE": "15",
    "POSTGRES_CONNECT_TIMEOUT": "5",
    "GUNICORN_LOG_LEVEL": "info",
}
path = Path(".env.staging")
path.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
os.chmod(path, 0o600)
print("Created .env.staging with generated secrets (values not displayed). Permissions: 0600")
PY
