"""Staging-only settings for the small Liara IaaS trial VM.

This inherits production database, Redis, private-storage and security defaults,
then relaxes HTTPS-only behavior solely because staging is accessed through an
SSH tunnel on 127.0.0.1. Do not use this module for the public production site.
"""
from __future__ import annotations

from .production import *  # noqa: F403

# Staging is reachable only through the host loopback binding (127.0.0.1:8000)
# and an SSH tunnel. Public production must continue using hmdbareblagh.production.
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
SECURE_PROXY_SSL_HEADER = None

# There is no trusted HTTP reverse proxy in the initial staging topology.
ACCOUNTS_TRUSTED_PROXY_IPS = []
AUDIT_TRUSTED_PROXY_CIDRS = []

# Keep the staging hostname narrow. Add a dedicated staging hostname only when
# a reverse proxy and TLS certificate are configured deliberately.
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
CSRF_TRUSTED_ORIGINS = ["http://localhost", "http://127.0.0.1"]
