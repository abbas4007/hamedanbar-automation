from __future__ import annotations
from apps.accounts.member_import import resolve_member_profile_config
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.organizations.models import Association

from apps.accounts.staff_lawyer_views import SESSION_KEY, _file_path


class StaffLawyerManagementViewTests(TestCase):

    def setUp(self):
        self.temp_directory = TemporaryDirectory()
        self.addCleanup(self.temp_directory.cleanup)

        root = Path(self.temp_directory.name)

        self.settings_override = override_settings(
            DEBUG=True,
            UPLOAD_QUARANTINE_ROOT=root / "private_quarantine",
            MEDIA_ROOT=root / "public_media",
            CLAMAV_ENABLED=False,
            CLAMAV_REQUIRED=False,
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        # The importer attaches member profiles to the active bar association.
        # Seed exactly one active association for deterministic single-association tests.
        self.association = Association.objects.create(
            name="کانون آزمایشی واردسازی",
            code="TEST-LAWYER-IMPORT",
            is_active=True,
        )

        User = get_user_model()

        self.admin = User.objects.create(
            username="lawyer-import-admin",
            is_active=True,
            is_staff=True,
            is_superuser=True,
        )

        self.client.force_login(self.admin)

        self.url = reverse("accounts:staff_lawyers")

    def make_excel(self):
        output = BytesIO()

        workbook = Workbook()
        worksheet = workbook.active

        worksheet.append([
            "شماره موبایل",
            "نام",
            "نام خانوادگی",
            "کد ملی",
            "شماره عضویت",
        ])

        worksheet.append([
            "09120000061",
            "آزمایشی",
            "کاربر",
            "0084575948",
            "MEM-PREVIEW-061",
        ])

        workbook.save(output)
        workbook.close()

        return output.getvalue()

    def upload_excel(self, filename="lawyers.xlsx"):
        return SimpleUploadedFile(
            filename,
            self.make_excel(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

    def test_anonymous_user_is_redirected_to_staff_login(self):
        self.client.logout()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            reverse("accounts:staff_login"),
            response.url,
        )

    def test_non_superuser_cannot_access_lawyer_management(self):
        User = get_user_model()

        staff = User.objects.create(
            username="ordinary-staff",
            is_active=True,
            is_staff=True,
            is_superuser=False,
        )

        self.client.force_login(staff)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_valid_excel_upload_creates_private_preview_without_database_writes(self):
        User = get_user_model()

        response = self.client.post(
            self.url,
            {"excel_file": self.upload_excel()},
        )

        self.assertEqual(response.status_code, 302)

        session = self.client.session
        pending = session[SESSION_KEY]

        self.assertEqual(pending["owner_id"], self.admin.pk)
        self.assertEqual(pending["original_name"], "lawyers.xlsx")

        staged_path = _file_path(pending["token"])

        self.assertTrue(staged_path.is_file())

        private_root = Path(
            session_value := self.settings_override.options[
                "UPLOAD_QUARANTINE_ROOT"
            ]
        ).resolve()

        self.assertTrue(staged_path.resolve().is_relative_to(private_root))
        self.assertFalse(
            staged_path.resolve().is_relative_to(
                self.settings_override.options["MEDIA_ROOT"].resolve()
            )
        )

        preview_response = self.client.get(self.url)

        self.assertEqual(preview_response.status_code, 200)
        self.assertContains(preview_response, "نتیجه پیش‌نمایش")
        self.assertContains(preview_response, "09120000061")
        self.assertContains(preview_response, "MEM-PREVIEW-061")

        # Preview must not create a User account.
        self.assertFalse(
            User.objects.filter(mobile="09120000061").exists()
        )

    def test_macro_enabled_extension_is_rejected(self):
        response = self.client.post(
            self.url,
            {"excel_file": self.upload_excel("lawyers.xlsm")},
        )

        self.assertEqual(response.status_code, 302)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_expired_preview_file_is_deleted(self):
        self.client.post(
            self.url,
            {"excel_file": self.upload_excel()},
        )

        session = self.client.session
        pending = session[SESSION_KEY]

        staged_path = _file_path(pending["token"])

        self.assertTrue(staged_path.exists())

        pending["created_at"] = int(time.time()) - (31 * 60)

        session[SESSION_KEY] = pending
        session.save()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(staged_path.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_commit_creates_lawyer_and_profile_and_removes_pending_file(self):
        User = get_user_model()
        profile_config = resolve_member_profile_config()

        upload_response = self.client.post(
            self.url,
            {"excel_file": self.upload_excel()},
        )

        self.assertEqual(upload_response.status_code, 302)

        pending = self.client.session[SESSION_KEY]
        staged_path = _file_path(pending["token"])

        self.assertTrue(staged_path.exists())

        commit_url = reverse("accounts:staff_lawyer_import_commit")

        response = self.client.post(
            commit_url,
            {"confirm_import": "1"},
        )

        self.assertEqual(response.status_code, 302)

        user = User.objects.get(mobile="09120000061")

        profile = profile_config.model.objects.get(
            **{profile_config.user_field.name: user}
        )

        self.assertEqual(
            getattr(profile, profile_config.national_code_field.name),
            "0084575948",
        )

        self.assertEqual(
            getattr(profile, profile_config.membership_number_field.name),
            "MEM-PREVIEW-061",
        )
        self.assertEqual(profile.member_type, profile_config.model.MemberType.LAWYER)

        self.assertFalse(staged_path.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

        # Repeated submission must not create a second account.
        self.client.post(
            commit_url,
            {"confirm_import": "1"},
        )

        self.assertEqual(
            User.objects.filter(mobile="09120000061").count(),
            1,
        )

    def test_trainee_type_is_preserved_from_upload_through_commit(self):
        User = get_user_model()
        profile_config = resolve_member_profile_config()

        upload_response = self.client.post(
            self.url,
            {
                "excel_file": self.upload_excel("trainees.xlsx"),
                "member_type": "trainee",
            },
        )
        self.assertEqual(upload_response.status_code, 302)

        pending = self.client.session[SESSION_KEY]
        self.assertEqual(pending["member_type"], "trainee")

        preview_response = self.client.get(self.url)
        self.assertEqual(preview_response.status_code, 200)
        self.assertContains(preview_response, "کارآموز")

        # A forged value in the commit POST must not override the staged choice.
        response = self.client.post(
            reverse("accounts:staff_lawyer_import_commit"),
            {"confirm_import": "1", "member_type": "lawyer"},
        )
        self.assertEqual(response.status_code, 302)

        user = User.objects.get(mobile="09120000061")
        profile = profile_config.model.objects.get(
            **{profile_config.user_field.name: user}
        )
        self.assertEqual(profile.member_type, profile_config.model.MemberType.TRAINEE)

    def test_invalid_member_type_is_rejected_before_staging_upload(self):
        response = self.client.post(
            self.url,
            {
                "excel_file": self.upload_excel(),
                "member_type": "not-a-member-type",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(SESSION_KEY, self.client.session)
