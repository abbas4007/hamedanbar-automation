from __future__ import annotations

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import ResolverMatch

from apps.members.models import MemberProfile
from .context import audit_context
from .middleware import AuditLogMiddleware
from .models import AuditEvent
from .services import get_client_ip, log_login_succeeded, record_event


class AuditLogTests(TestCase):
    def setUp(self):
        self.user_model = get_user_model()
        self.user = self.user_model(username="audit-test-user")
        self.user.set_password("not-a-real-password")
        self.user.save()

    def test_event_keeps_actor_and_request_metadata_without_request_body(self):
        with audit_context(actor=self.user, ip_address="203.0.113.10", method="POST", path="/accounts/profile/"):
            event = record_event(
                "test.event",
                summary="آزمایش ثبت رویداد",
                metadata={"national_code": "0012345678", "status": "ok"},
            )
        self.assertIsNotNone(event)
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.ip_address, "203.0.113.10")
        self.assertNotIn("0012345678", str(event.metadata))

    def test_sensitive_metadata_keys_are_recursively_redacted(self):
        event = record_event(
            "test.recursive_redaction",
            summary="recursive redaction",
            metadata={
                "national_code": "0012345678",
                "member_mobile": "09121234567",
                "safe_status": "active",
                "nested": {
                    "contact_email": "lawyer@example.test",
                    "security": {"refresh_token": "secret-token-value"},
                },
            },
            changes={
                "national_code": {
                    "before": "0011111111",
                    "after": "0022222222",
                },
            },
        )
        self.assertEqual(event.metadata["national_code"], "[REDACTED]")
        self.assertEqual(event.metadata["member_mobile"], "[REDACTED]")
        self.assertEqual(event.metadata["safe_status"], "active")
        self.assertEqual(event.metadata["nested"]["contact_email"], "[REDACTED]")
        self.assertEqual(
            event.metadata["nested"]["security"]["refresh_token"], "[REDACTED]"
        )
        self.assertEqual(event.changes["national_code"], "[REDACTED]")
        serialized = str(event.metadata) + str(event.changes)
        for secret in (
            "0012345678", "09121234567", "lawyer@example.test",
            "secret-token-value", "0011111111", "0022222222",
        ):
            self.assertNotIn(secret, serialized)

    def test_http_mutation_middleware_records_actor_ip_and_path_only(self):
        request = RequestFactory().post("/accounts/staff/lawyers/photos/commit/", data={"secret": "do-not-store"})
        request.user = self.user
        request.META["REMOTE_ADDR"] = "198.51.100.22"
        middleware = AuditLogMiddleware(lambda req: HttpResponse("ok", status=200))
        response = middleware(request)
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(action="http.mutation_request")
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.ip_address, "198.51.100.22")
        self.assertNotIn("secret", event.request_path)
        self.assertNotIn("do-not-store", str(event.metadata))

    def test_forwarded_ip_is_ignored_unless_direct_proxy_is_trusted(self):
        request = RequestFactory().get("/")
        request.META["REMOTE_ADDR"] = "198.51.100.5"
        request.META["HTTP_X_FORWARDED_FOR"] = "203.0.113.9"
        self.assertEqual(get_client_ip(request)[0], "198.51.100.5")

    @override_settings(AUDIT_TRUSTED_PROXY_CIDRS=["198.51.100.0/24"])
    def test_forwarded_ip_is_used_only_for_trusted_proxy(self):
        request = RequestFactory().get("/")
        request.META["REMOTE_ADDR"] = "198.51.100.5"
        request.META["HTTP_X_FORWARDED_FOR"] = "203.0.113.9, 198.51.100.6"
        self.assertEqual(get_client_ip(request)[0], "203.0.113.9")

    def test_user_group_changes_are_captured(self):
        group = Group.objects.create(name="Audit Test Group")
        with audit_context(actor=self.user, ip_address="203.0.113.11"):
            self.user.groups.add(group)
        event = AuditEvent.objects.filter(action="permissions.user_groups_added").latest("pk")
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.target_object_id, str(self.user.pk))

    def test_member_profile_photo_change_records_uploader_and_ip(self):
        profile = MemberProfile.objects.create(
            user=self.user,
            member_type=MemberProfile.MemberType.LAWYER,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with override_settings(PRIVATE_MEDIA_ROOT=temp_dir):
                with audit_context(actor=self.user, ip_address="203.0.113.12", method="POST", path="/accounts/profile/photo/"):
                    profile.profile_photo.save(
                        "portrait.png",
                        SimpleUploadedFile("portrait.png", b"test-image-bytes", content_type="image/png"),
                        save=True,
                    )
                event = AuditEvent.objects.filter(action="profile_photo.uploaded").latest("pk")
                self.assertEqual(event.actor_id, self.user.pk)
                self.assertEqual(event.ip_address, "203.0.113.12")
                self.assertEqual(event.target_object_id, str(profile.pk))
                self.assertEqual(event.metadata["member_user_id"], self.user.pk)
                profile.profile_photo.storage.delete(profile.profile_photo.name)

    def test_photo_storage_hook_captures_queryset_update_with_request_actor_and_ip(self):
        profile = MemberProfile.objects.create(
            user=self.user,
            member_type=MemberProfile.MemberType.LAWYER,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with override_settings(PRIVATE_MEDIA_ROOT=temp_dir):
                request = RequestFactory().post(
                    "/accounts/staff/lawyers/photos/commit/",
                    data={"batch": "not-recorded"},
                )
                request.user = self.user
                request.META["REMOTE_ADDR"] = "203.0.113.21"

                def commit_bulk_photo(req):
                    profile.profile_photo.save(
                        "batch-photo.png",
                        SimpleUploadedFile("batch-photo.png", b"bulk-photo", content_type="image/png"),
                        save=False,
                    )
                    # Deliberately bypass model save signals, as a bulk importer may do.
                    MemberProfile.objects.filter(pk=profile.pk).update(
                        profile_photo=profile.profile_photo.name
                    )
                    return HttpResponse("ok", status=200)

                response = AuditLogMiddleware(commit_bulk_photo)(request)
                self.assertEqual(response.status_code, 200)
                event = AuditEvent.objects.filter(
                    action="profile_photo.uploaded",
                    target_object_id=str(profile.pk),
                ).latest("pk")
                self.assertEqual(event.actor_id, self.user.pk)
                self.assertEqual(event.ip_address, "203.0.113.21")
                self.assertTrue(event.metadata["assignment_confirmed"])
                profile.profile_photo.storage.delete(profile.profile_photo.name)

    def test_member_profile_sensitive_values_are_not_copied_into_audit(self):
        profile = MemberProfile.objects.create(
            user=self.user,
            member_type=MemberProfile.MemberType.LAWYER,
            office_phone="02112345678",
        )
        with audit_context(actor=self.user, ip_address="203.0.113.13"):
            profile.office_phone = "02112345679"
            profile.membership_status = MemberProfile.MembershipStatus.SUSPENDED
            profile.save()
        events = AuditEvent.objects.filter(target_model="MemberProfile", target_object_id=str(profile.pk))
        update_event = events.filter(action="model.updated").latest("pk")
        self.assertIn("office_phone", update_event.changed_fields)
        self.assertNotIn("02112345679", str(update_event.changes))


    def test_successful_login_is_attributed_to_the_authenticated_user(self):
        request = RequestFactory().post("/accounts/login/")
        request.META["REMOTE_ADDR"] = "203.0.113.44"
        with audit_context(ip_address="203.0.113.44", method="POST", path="/accounts/login/"):
            log_login_succeeded(sender=None, request=request, user=self.user)
        event = AuditEvent.objects.get(action="security.login_succeeded")
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.ip_address, "203.0.113.44")

    def test_deleting_user_preserves_audit_event_and_actor_snapshot(self):
        with audit_context(actor=self.user, ip_address="203.0.113.46"):
            event = record_event("test.actor_snapshot", summary="actor snapshot")
        actor_id = str(self.user.pk)
        self.user.delete()
        event.refresh_from_db()
        self.assertIsNone(event.actor_id)
        self.assertEqual(event.actor_id_snapshot, actor_id)


    def test_django_admin_mutations_are_mirrored_without_object_repr(self):
        profile = MemberProfile.objects.create(
            user=self.user,
            member_type=MemberProfile.MemberType.LAWYER,
        )
        content_type = ContentType.objects.get_for_model(MemberProfile)
        with audit_context(actor=self.user, ip_address="203.0.113.45", method="POST", path="/admin/members/memberprofile/1/change/"):
            LogEntry.objects.create(
                user=self.user,
                content_type=content_type,
                object_id=str(profile.pk),
                object_repr="Private person name must not be copied",
                action_flag=CHANGE,
                change_message='[{"changed": {"fields": ["profile_photo"]}}]',
            )
        event = AuditEvent.objects.get(action="admin.object_changed")
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.ip_address, "203.0.113.45")
        self.assertEqual(event.target_model, "MemberProfile")
        self.assertEqual(event.target_object_id, str(profile.pk))
        self.assertNotIn("Private person name", str(event.metadata))


    def test_bulk_django_admin_actions_are_mirrored(self):
        other_user = self.user_model(username="audit-test-user-2")
        other_user.save()
        profiles = [
            MemberProfile.objects.create(user=self.user, member_type=MemberProfile.MemberType.LAWYER),
            MemberProfile.objects.create(user=other_user, member_type=MemberProfile.MemberType.LAWYER),
        ]
        with audit_context(actor=self.user, ip_address="203.0.113.47", method="POST", path="/admin/members/memberprofile/"):
            LogEntry.objects.log_actions(
                user_id=self.user.pk,
                queryset=profiles,
                action_flag=CHANGE,
                change_message='[{"changed": {"fields": ["profile_photo"]}}]',
            )
        events = AuditEvent.objects.filter(
            action="admin.object_changed",
            target_model="MemberProfile",
        )
        self.assertEqual(events.count(), 2)
        self.assertEqual(set(events.values_list("actor_id", flat=True)), {self.user.pk})
        self.assertEqual(set(events.values_list("ip_address", flat=True)), {"203.0.113.47"})

    def test_route_name_is_captured_before_view_and_survives_response(self):
        request = RequestFactory().post("/accounts/staff/lawyers/photos/commit/")
        request.user = self.user
        request.META["REMOTE_ADDR"] = "198.51.100.70"

        def unnamed_photo_commit_view(req):
            return HttpResponse("ok")

        request.resolver_match = ResolverMatch(
            func=unnamed_photo_commit_view,
            args=(),
            kwargs={},
        )
        middleware = AuditLogMiddleware(lambda req: HttpResponse("ok", status=200))
        middleware.process_request(request)
        middleware.process_view(request, unnamed_photo_commit_view, (), {})
        response = middleware.process_response(request, HttpResponse("ok", status=200))

        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(action="http.mutation_request")
        self.assertEqual(
            event.route_name,
            f"{unnamed_photo_commit_view.__module__}.{unnamed_photo_commit_view.__qualname__}",
        )

    def test_named_route_is_captured_with_namespace(self):
        request = RequestFactory().post("/accounts/staff/lawyers/photos/commit/")
        request.user = self.user
        request.META["REMOTE_ADDR"] = "198.51.100.71"

        def photo_commit_view(req):
            return HttpResponse("ok")

        request.resolver_match = ResolverMatch(
            func=photo_commit_view,
            args=(),
            kwargs={},
            url_name="staff_lawyer_photo_commit",
            app_names=["members"],
            namespaces=["members"],
        )
        middleware = AuditLogMiddleware(lambda req: HttpResponse("ok", status=200))
        middleware.process_request(request)
        middleware.process_view(request, photo_commit_view, (), {})
        middleware.process_response(request, HttpResponse("ok", status=200))

        event = AuditEvent.objects.get(action="http.mutation_request")
        self.assertEqual(event.route_name, "members:staff_lawyer_photo_commit")

    def test_event_string_uses_active_local_timezone(self):
        from django.utils import timezone

        event = record_event("test.local_time_display", summary="local time display")
        expected = timezone.localtime(event.created_at).strftime("%Y-%m-%d %H:%M:%S")
        self.assertTrue(str(event).startswith(expected))

    def test_audit_events_are_append_only(self):
        event = record_event("append.only", summary="append only")
        event.summary = "tampered"
        with self.assertRaises(Exception):
            event.save()
        with self.assertRaises(Exception):
            AuditEvent.objects.filter(pk=event.pk).update(summary="tampered")

    # HMDB_AUDITLOG_AUTH_EVENT_CLASSIFICATION_TESTS_V1
    def test_admin_login_is_recorded_as_authentication_not_generic_mutation(self):
        from django.contrib.auth.models import AnonymousUser
        from types import SimpleNamespace

        request = RequestFactory().post(
            "/admin/login/",
            data={"username": "taheri", "password": "must-never-be-stored"},
        )
        request.user = AnonymousUser()
        request.resolver_match = SimpleNamespace(view_name="admin:login")
        request.META["REMOTE_ADDR"] = "203.0.113.50"

        def login_view(req):
            # Django's user_logged_in signal reaches this same audit context.
            log_login_succeeded(sender=None, request=req, user=self.user)
            return HttpResponse("redirect", status=302)

        response = AuditLogMiddleware(login_view)(request)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditEvent.objects.filter(action="security.login_succeeded").exists())
        self.assertFalse(AuditEvent.objects.filter(action="http.mutation_request").exists())
        event = AuditEvent.objects.get(action="security.login_succeeded")
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.route_name, "admin:login")
        self.assertNotIn("must-never-be-stored", str(event.metadata))

    def test_failed_login_is_not_duplicated_as_generic_http_mutation(self):
        from django.contrib.auth.models import AnonymousUser
        from types import SimpleNamespace
        from .services import log_login_failed

        request = RequestFactory().post(
            "/admin/login/",
            data={"username": "taheri", "password": "must-never-be-stored"},
        )
        request.user = AnonymousUser()
        request.resolver_match = SimpleNamespace(view_name="admin:login")
        request.META["REMOTE_ADDR"] = "203.0.113.51"

        def failed_login_view(req):
            log_login_failed(
                request=req,
                credentials={"username": "taheri", "password": "must-never-be-stored"},
            )
            return HttpResponse("login form", status=200)

        response = AuditLogMiddleware(failed_login_view)(request)
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(action="security.login_failed")
        self.assertEqual(event.ip_address, "203.0.113.51")
        self.assertFalse(AuditEvent.objects.filter(action="http.mutation_request").exists())
        self.assertNotIn("must-never-be-stored", str(event.metadata))

    def test_logout_is_not_recorded_as_generic_http_mutation(self):
        from types import SimpleNamespace
        from .services import log_logout

        request = RequestFactory().post("/admin/logout/")
        request.user = self.user
        request.resolver_match = SimpleNamespace(view_name="admin:logout")
        request.META["REMOTE_ADDR"] = "203.0.113.52"

        def logout_view(req):
            log_logout(sender=None, request=req, user=self.user)
            return HttpResponse("redirect", status=302)

        response = AuditLogMiddleware(logout_view)(request)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditEvent.objects.filter(action="security.logout").exists())
        self.assertFalse(AuditEvent.objects.filter(action="http.mutation_request").exists())
