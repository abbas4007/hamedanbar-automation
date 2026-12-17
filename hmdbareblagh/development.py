"""Optional local/development settings overlay.

The normal manage.py default remains hmdbareblagh.settings. This module is
opt-in only and never imports production environment variables or services.
"""
from __future__ import annotations

# HMB_DEVELOPMENT_SETTINGS_OVERLAY_V2

from .settings import *  # noqa: F403

DEBUG = True
CLAMAV_ENABLED = False
CLAMAV_REQUIRED = False
PRIVATE_MEDIA_ZIP_AT_REST = False
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
