"""Dedicated Celery application for hmdbareblagh production containers."""
from __future__ import annotations

# HMB_PRODUCTION_DEPLOY_OVERLAY_V2

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hmdbareblagh.production")

app = Celery("hmdbareblagh")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
