import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("actor_id_snapshot", models.CharField(blank=True, db_index=True, max_length=64)),
                ("actor_username_snapshot", models.CharField(blank=True, max_length=150)),
                ("action", models.CharField(db_index=True, max_length=100)),
                ("category", models.CharField(blank=True, db_index=True, max_length=40)),
                ("result", models.CharField(choices=[("success", "موفق"), ("failure", "ناموفق"), ("partial", "ناقص / نیازمند بررسی"), ("info", "اطلاع‌رسانی")], db_index=True, default="info", max_length=12)),
                ("summary", models.CharField(blank=True, max_length=300)),
                ("target_app", models.CharField(blank=True, db_index=True, max_length=80)),
                ("target_model", models.CharField(blank=True, db_index=True, max_length=100)),
                ("target_object_id", models.CharField(blank=True, db_index=True, max_length=100)),
                ("target_label", models.CharField(blank=True, max_length=200)),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True, unpack_ipv4=True)),
                ("ip_source", models.CharField(blank=True, max_length=24)),
                ("user_agent", models.CharField(blank=True, max_length=500)),
                ("http_method", models.CharField(blank=True, max_length=10)),
                ("route_name", models.CharField(blank=True, db_index=True, max_length=180)),
                ("request_path", models.CharField(blank=True, max_length=500)),
                ("request_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("source", models.CharField(db_index=True, default="system", max_length=24)),
                ("changed_fields", models.JSONField(blank=True, default=list)),
                ("changes", models.JSONField(blank=True, default=dict)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "رویداد ممیزی",
                "verbose_name_plural": "دفتر وقایع سامانه",
                "ordering": ("-created_at", "-pk"),
                "permissions": [("view_auditlog_sensitive", "Can view sensitive audit event details")],
            },
        ),
        migrations.AddIndex(model_name="auditevent", index=models.Index(fields=["actor", "created_at"], name="aud_evt_actor_time")),
        migrations.AddIndex(model_name="auditevent", index=models.Index(fields=["action", "created_at"], name="aud_evt_action_time")),
        migrations.AddIndex(model_name="auditevent", index=models.Index(fields=["target_app", "target_model", "target_object_id"], name="aud_evt_target_idx")),
        migrations.AddIndex(model_name="auditevent", index=models.Index(fields=["ip_address", "created_at"], name="aud_evt_ip_time")),
    ]
