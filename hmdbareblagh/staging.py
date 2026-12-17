"""Temporary public HTTP staging configuration for the Liara IaaS VM.

This configuration is for staging only.
Never use it for the public production site or real confidential data.
"""
from __future__ import annotations

from .production import *  # noqa: F403

# Temporary HTTP-only access for staging.
# Enable HTTPS before using real accounts or confidential information.
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
SECURE_PROXY_SSL_HEADER = None

# Trusted proxy settings are inherited from production.py.
# NGINX_PROXY_CIDR must match the fixed Nginx IP in Docker Compose.