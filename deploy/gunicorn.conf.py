"""Gunicorn configuration for the Django production container."""
from __future__ import annotations

import os

bind = "0.0.0.0:8000"
worker_class = "gthread"
workers = int(os.getenv("WEB_CONCURRENCY", "3"))
threads = int(os.getenv("GUNICORN_THREADS", "2"))

# Letter scanning, large exports, and database-bound views can take longer
# than a typical short API request. Nginx buffers client traffic in front.
timeout = int(os.getenv("GUNICORN_TIMEOUT", "240"))
graceful_timeout = 30
keepalive = 5

max_requests = 1200
max_requests_jitter = 150

# Trust forwarded scheme/IP metadata only from the fixed Nginx container.
forwarded_allow_ips = os.getenv("GUNICORN_FORWARDER_ALLOW_IPS", "172.30.250.10")
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}

limit_request_line = 8190
limit_request_fields = 100
limit_request_field_size = 8190

# Do not log query strings: they may contain identifiers or one-time tokens.
accesslog = "-"
access_log_format = '%({x-real-ip}i)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(B)s %(L)s'
errorlog = "-"
loglevel = os.getenv("GUNICORN_LOG_LEVEL", "info")
capture_output = True

umask = 0o027
worker_tmp_dir = "/dev/shm"

# Disable the unnecessary Gunicorn control socket in Docker.
control_socket_disable = True
