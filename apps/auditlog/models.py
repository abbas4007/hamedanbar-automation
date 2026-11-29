from __future__ import annotations

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class AuditEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        # Django's Collector uses QuerySet.update(actor=None) for the FK's
        # on_delete=SET_NULL behavior. Permit only that referential nulling;
        # every content-bearing update remains forbidden.
        if set(kwargs) in ({"actor"}, {"actor_id"}) and next(iter(kwargs.values())) is None:
            return super().update(**kwargs)
        raise ValidationError("Audit events are append-only and cannot be updated.")

    def delete(self):
        raise ValidationError("Audit events are append-only and cannot be deleted.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Audit events are append-only and cannot be updated.")


class AuditEvent(models.Model):
    class Result(models.TextChoices):
        SUCCESS = "success", "موفق"
        FAILURE = "failure", "ناموفق"
        PARTIAL = "partial", "ناقص / نیازمند بررسی"
        INFO = "info", "اطلاع‌رسانی"

    event_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    actor_id_snapshot = models.CharField(max_length=64, blank=True, db_index=True)
    actor_username_snapshot = models.CharField(max_length=150, blank=True)

    action = models.CharField(max_length=100, db_index=True)
    category = models.CharField(max_length=40, db_index=True, blank=True)
    result = models.CharField(
        max_length=12,
        choices=Result.choices,
        default=Result.INFO,
        db_index=True,
    )
    summary = models.CharField(max_length=300, blank=True)

    target_app = models.CharField(max_length=80, blank=True, db_index=True)
    target_model = models.CharField(max_length=100, blank=True, db_index=True)
    target_object_id = models.CharField(max_length=100, blank=True, db_index=True)
    target_label = models.CharField(max_length=200, blank=True)

    ip_address = models.GenericIPAddressField(null=True, blank=True, unpack_ipv4=True)
    ip_source = models.CharField(max_length=24, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    http_method = models.CharField(max_length=10, blank=True)
    route_name = models.CharField(max_length=180, blank=True, db_index=True)
    request_path = models.CharField(max_length=500, blank=True)
    request_id = models.UUIDField(null=True, blank=True, db_index=True)
    source = models.CharField(max_length=24, default="system", db_index=True)

    changed_fields = models.JSONField(default=list, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    objects = AuditEventQuerySet.as_manager()

    class Meta:
        verbose_name = "رویداد ممیزی"
        verbose_name_plural = "دفتر وقایع سامانه"
        ordering = ("-created_at", "-pk")
        permissions = [
            ("view_auditlog_sensitive", "Can view sensitive audit event details"),
        ]
        indexes = [
            models.Index(fields=("actor", "created_at"), name="aud_evt_actor_time"),
            models.Index(fields=("action", "created_at"), name="aud_evt_action_time"),
            models.Index(
                fields=("target_app", "target_model", "target_object_id"),
                name="aud_evt_target_idx",
            ),
            models.Index(fields=("ip_address", "created_at"), name="aud_evt_ip_time"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Audit events are append-only and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit events are append-only and cannot be deleted.")

    # HMDB_AUDITLOG_ROUTE_AND_LOCALTIME_V1
    def __str__(self):
        if self.created_at is None:
            timestamp = "unknown-time"
        else:
            local_created_at = (
                timezone.localtime(self.created_at)
                if timezone.is_aware(self.created_at)
                else self.created_at
            )
            timestamp = local_created_at.strftime("%Y-%m-%d %H:%M:%S")
        return f"{timestamp} | {self.action} | {self.actor_username_snapshot or 'system'}"
