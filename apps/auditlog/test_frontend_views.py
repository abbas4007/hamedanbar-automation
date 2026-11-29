from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from .models import AuditEvent
from .signals import _extract_admin_change_fields


class AdminChangeMessageTests(TestCase):
    def test_extracts_and_maps_django_field_label(self):
        user_model = get_user_model()
        field = user_model._meta.get_field("first_name")
        entry = type("Entry", (), {
            "change_message": json.dumps([{"changed": {"fields": [str(field.verbose_name)]}}])
        })()
        names, labels = _extract_admin_change_fields(entry, user_model)
        self.assertEqual(names, ["first_name"])
        self.assertEqual(labels, [str(field.verbose_name)])

    def test_extracts_multiple_field_labels_without_duplicates(self):
        user_model = get_user_model()
        first = str(user_model._meta.get_field("first_name").verbose_name)
        last = str(user_model._meta.get_field("last_name").verbose_name)
        entry = type("Entry", (), {
            "change_message": json.dumps([
                {"changed": {"fields": [first, last, first]}},
            ])
        })()
        names, labels = _extract_admin_change_fields(entry, user_model)
        self.assertEqual(names, ["first_name", "last_name"])
        self.assertEqual(labels, [first, last])

    def test_invalid_or_legacy_change_message_is_safe(self):
        entry = type("Entry", (), {"change_message": "Updated successfully"})()
        names, labels = _extract_admin_change_fields(entry, get_user_model())
        self.assertEqual(names, [])
        self.assertEqual(labels, [])


class AuditFrontendPermissionTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="audit_viewer_test", password="test-password-123", is_active=True
        )
        self.permission = Permission.objects.get(
            content_type__app_label="auditlog",
            codename="view_auditlog_sensitive",
        )

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("auditlog:event_list"))
        self.assertEqual(response.status_code, 302)

    def test_authenticated_user_without_audit_permission_is_forbidden(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("auditlog:event_list"))
        self.assertEqual(response.status_code, 403)

    def test_authorized_user_can_view_filtered_event_list(self):
        self.user.user_permissions.add(self.permission)
        self.client.force_login(self.user)
        AuditEvent.objects.create(
            action="model.updated",
            category="model_change",
            result=AuditEvent.Result.SUCCESS,
            summary="تغییر یک فیلد غیرحساس",
            actor_id_snapshot=str(self.user.pk),
            actor_username_snapshot=self.user.get_username(),
            target_app="members",
            target_model="MemberProfile",
            target_object_id="2",
            changed_fields=["office_phone"],
            changes={"office_phone": {"before": "09120000000", "after": "09121111111"}},
        )
        response = self.client.get(reverse("auditlog:event_list"), {"action": "model.updated"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "model.updated")
        self.assertContains(response, "MemberProfile")

    def test_detail_redacts_sensitive_legacy_values(self):
        self.user.user_permissions.add(self.permission)
        self.client.force_login(self.user)
        event = AuditEvent.objects.create(
            action="model.updated",
            category="model_change",
            result=AuditEvent.Result.SUCCESS,
            summary="تغییر اطلاعات پروفایل",
            actor_id_snapshot=str(self.user.pk),
            actor_username_snapshot=self.user.get_username(),
            changes={
                "office_phone": {"before": "09120000000", "after": "09121111111"},
                "national_code": "0012345678",
            },
            metadata={"mobile": "09120000000"},
        )
        response = self.client.get(reverse("auditlog:event_detail", args=[event.event_id]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "09120000000")
        self.assertNotContains(response, "09121111111")
        self.assertNotContains(response, "0012345678")
        self.assertContains(response, "REDACTED")
