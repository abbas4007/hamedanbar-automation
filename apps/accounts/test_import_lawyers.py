"""Integration tests for transactional behavior of the lawyer Excel importer.

Place this file at apps/accounts/test_import_lawyers.py.
The tests use the project's real AUTH_USER_MODEL and members.MemberProfile.
"""
from __future__ import annotations

from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.db import IntegrityError
from apps.accounts.management.commands.import_lawyers import Command as ImportLawyersCommand
from django.test import TestCase

from apps.accounts.member_import import resolve_member_profile_config
from apps.organizations.models import Association
from apps.organizations.appointment_models import MemberAssociationMembership

try:
    from openpyxl import Workbook
except ImportError:  # pragma: no cover - project dependency is required by command
    Workbook = None


HEADERS = ["شماره موبایل", "نام", "نام خانوادگی", "کد ملی", "شماره عضویت"]


class LawyerImportTransactionTests(TestCase):
    """Verify rollback behavior using the actual User and MemberProfile models."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if Workbook is None:
            raise RuntimeError("برای اجرای تست‌های واردسازی، openpyxl نصب باشد.")
        cls.User = get_user_model()
        cls.profile_config = resolve_member_profile_config()
        cls.Profile = cls.profile_config.model

    def setUp(self):
        self.temp_directory = TemporaryDirectory()
        self.addCleanup(self.temp_directory.cleanup)
        self.association = Association.objects.create(
            name="کانون وکلای دادگستری همدان",
            code="HMD",
            is_active=True,
        )

    def make_excel(
        self,
        filename: str,
        rows: list[list[object]],
        headers: list[str] | None = None,
    ) -> Path:
        path = Path(self.temp_directory.name) / filename
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "واردسازی"
        worksheet.append(headers or HEADERS)
        for row in rows:
            worksheet.append(row)
        workbook.save(path)
        workbook.close()
        return path

    def patch_profile_save_to_fail_for_mobile(self, failing_mobile: str):
        """Return a patch making MemberProfile.save fail for one target row only."""
        original_save = self.Profile.save
        user_relation_name = self.profile_config.user_field.name

        def save_with_forced_failure(instance, *args, **kwargs):
            linked_user = getattr(instance, user_relation_name)
            if linked_user.mobile == failing_mobile:
                raise IntegrityError("خطای اجباری برای آزمایش Rollback پرونده")
            return original_save(instance, *args, **kwargs)

        return patch.object(self.Profile, "save", new=save_with_forced_failure)
    def test_invalid_headers_release_excel_file_handle(self):
        excel_path = self.make_excel(
            "invalid_headers.xlsx",
            [],
            headers=["عنوان نامعتبر"],
        )

        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                stdout=StringIO(),
            )

        # On Windows this raises PermissionError if the read-only
        # worksheet generator still owns an open XML stream from the XLSX archive.
        excel_path.unlink()
        self.assertFalse(excel_path.exists())

    def test_commit_rolls_back_new_user_when_profile_creation_fails(self):
        mobile = "09120000011"
        excel_path = self.make_excel(
            "one_row.xlsx",
            [[mobile, "آزمایشی", "Rollback", "0084575948", "TX-ROLLBACK-001"]],
        )

        with self.patch_profile_save_to_fail_for_mobile(mobile):
            with self.assertRaises(CommandError):
                call_command("import_lawyers", str(excel_path), "--commit", stdout=StringIO())

        # User was created before profile.save(), but the row savepoint and the
        # outer transaction must roll the new account back as well.
        self.assertFalse(self.User._default_manager.filter(mobile=mobile).exists())
        self.assertFalse(
            self.Profile.objects.filter(
                **{self.profile_config.national_code_field.name: "0084575948"}
            ).exists()
        )

    def test_skip_invalid_rolls_back_only_failed_row_and_commits_good_row(self):
        failing_mobile = "09120000012"
        successful_mobile = "09120000013"
        excel_path = self.make_excel(
            "two_rows.xlsx",
            [
                [failing_mobile, "آزمایشی", "ناموفق", "0084575948", "TX-SKIP-001"],
                [successful_mobile, "آزمایشی", "موفق", "1234567806", "TX-SKIP-002"],
            ],
        )
        output = StringIO()

        with self.patch_profile_save_to_fail_for_mobile(failing_mobile):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                "--skip-invalid",
                stdout=output,
            )

        # The failed row must leave neither a User nor a MemberProfile behind.
        self.assertFalse(self.User._default_manager.filter(mobile=failing_mobile).exists())
        self.assertFalse(
            self.Profile.objects.filter(
                **{self.profile_config.national_code_field.name: "0084575948"}
            ).exists()
        )

        # The healthy row must commit as a complete User/Profile pair.
        successful_user = self.User._default_manager.get(mobile=successful_mobile)
        successful_profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: successful_user}
        )
        self.assertEqual(
            getattr(successful_profile, self.profile_config.national_code_field.name),
            "1234567806",
        )
        self.assertTrue(
            successful_user.groups.filter(name = "Members").exists()
        )

        self.assertFalse(
            successful_user.groups.filter(name = "Lawyers").exists()
        )
        self.assertIn("خطاهای زمان ثبت", output.getvalue())
        self.assertIn("خطاهای نهایی: 1", output.getvalue())

    def test_import_accepts_license_number_excel_header(self) :
        from apps.organizations.models import Association

        mobile = "09120000044"
        license_number = "LIC-HEADER-0044"

        excel_path = self.make_excel(
            "license_number_header.xlsx",
            [[mobile, "آزمایشی", "عضو", "3456789017", license_number]],
            headers = [
                "شماره موبایل",
                "نام",
                "نام خانوادگی",
                "کد ملی",
                "license_number",
            ],
        )

        association_code = Association.objects.filter(
            is_active = True
        ).values_list("code", flat = True).get()

        preview = ImportLawyersCommand().prepare_import(
            str(excel_path),
            association_code = association_code,
        )

        self.assertEqual(preview["non_empty_rows"], 1)
        self.assertEqual(len(preview["valid_records"]), 1)
        self.assertEqual(preview["issues"], [])
        self.assertEqual(
            preview["valid_records"][0].membership_number,
            license_number,
        )
        self.assertFalse(
            self.User._default_manager.filter(mobile = mobile).exists()
        )


    def test_import_accepts_equal_legacy_identifier_columns_as_one_license_number(self):
        mobile = "09120000041"
        headers = HEADERS + ["شماره پرونده"]
        excel_path = self.make_excel(
            "equal_legacy_identifiers.xlsx",
            [[mobile, "پرونده", "واحد", "3456789017", "LIC-0041", "LIC-0041"]],
            headers=headers,
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=StringIO(),
        )

        user = self.User._default_manager.get(mobile=mobile)
        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )
        self.assertEqual(profile.license_number, "LIC-0041")

    def test_duplicate_case_number_in_excel_is_rejected_before_commit(self):
        headers = HEADERS + ["شماره پرونده"]
        excel_path = self.make_excel(
            "duplicate_case.xlsx",
            [
                ["09120000042", "اول", "عضو", "3456789017", "MEM-0042", "CASE-DUP"],
                ["09120000043", "دوم", "عضو", "2345678909", "MEM-0043", "CASE-DUP"],
            ],
            headers=headers,
        )

        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                stdout=StringIO(),
            )

        self.assertFalse(self.User._default_manager.filter(mobile="09120000042").exists())
        self.assertFalse(self.User._default_manager.filter(mobile="09120000043").exists())

    def test_commit_rechecks_membership_uniqueness_inside_transaction(self):
        """The write phase must re-check DB uniqueness even if preflight is stale."""
        existing_mobile = "09120000021"
        incoming_mobile = "09120000022"
        national_code = "1234567806"
        membership_number = "DB-UNIQUE-001"

        existing_user = self.User._default_manager.create_lawyer(
            mobile=existing_mobile, first_name="موجود", last_name="در دیتابیس"
        )
        from django.contrib.auth.models import Group
        lawyer_group, _ = Group.objects.get_or_create(name="Lawyers")
        existing_user.groups.add(lawyer_group)
        self.Profile.objects.create(
            **{
                self.profile_config.user_field.name: existing_user,
                self.profile_config.national_code_field.name: national_code,
                self.profile_config.membership_number_field.name: membership_number,
            }
        )

        excel_path = self.make_excel(
            "stale_preview.xlsx",
            [[incoming_mobile, "وارد", "کننده", "2345678909", membership_number]],
        )
        output = StringIO()

        # Simulate a stale preflight result: the write-time check must still
        # find the existing membership number and reject this row.
        with patch.object(
            ImportLawyersCommand, "_validate_against_database", return_value=None
        ):
            call_command(
                "import_lawyers", str(excel_path), "--commit", "--skip-invalid",
                stdout=output,
            )

        self.assertFalse(self.User._default_manager.filter(mobile=incoming_mobile).exists())
        self.assertEqual(
            self.Profile.objects.filter(
                **{self.profile_config.membership_number_field.name: membership_number}
            ).count(),
            1,
        )
        self.assertIn("شماره پرونده/پروانه تکراری", output.getvalue())
        self.assertIn("خطاهای نهایی: 1", output.getvalue())


    def test_commit_rechecks_case_header_alias_uniqueness_inside_transaction(self):
        existing_mobile = "09120000051"
        incoming_mobile = "09120000052"
        license_number = "LIC-DB-UNIQUE"

        existing_user = self.User._default_manager.create_lawyer(
            mobile=existing_mobile,
            first_name="موجود",
            last_name="دارنده پرونده",
        )
        self.Profile.objects.create(
            **{
                self.profile_config.user_field.name: existing_user,
                self.profile_config.membership_number_field.name: license_number,
            }
        )

        # The official number is supplied only through the legacy
        # "شماره پرونده" header. It must resolve to the same canonical field.
        excel_path = self.make_excel(
            "duplicate_license_from_case_alias.xlsx",
            [[incoming_mobile, "وارد", "کننده", "2345678909", "", license_number]],
            headers=HEADERS + ["شماره پرونده"],
        )
        output = StringIO()

        with patch.object(
            ImportLawyersCommand, "_validate_against_database", return_value=None
        ):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                "--skip-invalid",
                stdout=output,
            )

        self.assertFalse(self.User._default_manager.filter(mobile=incoming_mobile).exists())
        self.assertEqual(
            self.Profile.objects.filter(
                **{self.profile_config.membership_number_field.name: license_number}
            ).count(),
            1,
        )
        self.assertIn("شماره پرونده/پروانه تکراری", output.getvalue())

    def test_multiple_active_associations_require_explicit_code(self):
        Association.objects.create(
            name="کانون وکلای دادگستری مرکز",
            code="CTR",
            is_active=True,
        )
        mobile = "09120000991"
        excel_path = self.make_excel(
            "association_selection.xlsx",
            [[mobile, "عضو", "انتساب", "1234567806", "ASSOC-SEL-991"]],
        )

        with self.assertRaises(CommandError):
            call_command("import_lawyers", str(excel_path), "--commit", stdout=StringIO())
        self.assertFalse(self.User._default_manager.filter(mobile=mobile).exists())

        call_command(
            "import_lawyers",
            str(excel_path),
            "--association-code=HMD",
            "--commit",
            stdout=StringIO(),
        )
        user = self.User._default_manager.get(mobile=mobile)
        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )
        self.assertEqual(
            self.association,
            MemberAssociationMembership.objects.get(
                member_profile=profile,
                ended_at__isnull=True,
            ).association,
        )

    def test_transfer_destination_mismatch_rolls_back_member_import(self):
        mobile = "09120000992"
        national_code = "1234567806"
        excel_path = self.make_multisheet_excel(
            "association_transfer_mismatch.xlsx",
            member_rows=[[mobile, "عضو", "انتقال", national_code, "ASSOC-MISMATCH-992"]],
            education_rows=[],
            transfer_rows=[[
                national_code,
                "کانون وکلای دادگستری مرکز",
                "تهران",
                "تهران",
                "کانون وکلای دادگستری مرکز",
                "تهران",
                "تهران",
                "1400/03/20",
                "TRANSFER-MISMATCH-992",
                "1400/03/01",
                "مقصد متفاوت",
            ]],
        )

        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                stdout=StringIO(),
            )

        self.assertFalse(self.User._default_manager.filter(mobile=mobile).exists())
        self.assertFalse(
            self.Profile.objects.filter(national_code=national_code).exists()
        )
        self.assertEqual(0, MemberAssociationMembership.objects.count())

    def test_retries_once_after_integrity_error_in_row_savepoint(self):
        """A transient unique-key race gets one fresh read/write attempt."""
        mobile = "09120000031"
        excel_path = self.make_excel(
            "retry_after_integrity_error.xlsx",
            [[mobile, "آزمایشی", "تلاش مجدد", "3456789017", "TX-RETRY-001"]],
        )
        output = StringIO()
        original_import_one = ImportLawyersCommand._import_one_record
        calls = {"count": 0}

        def fail_once(command_self, **kwargs):
            if calls["count"] == 0:
                calls["count"] += 1
                raise IntegrityError("شبیه‌سازی تعارض یکتایی در تراکنش هم‌زمان")
            return original_import_one(command_self, **kwargs)

        with patch.object(ImportLawyersCommand, "_import_one_record", new=fail_once):
            call_command(
                "import_lawyers", str(excel_path), "--commit", stdout=output
            )

        self.assertEqual(calls["count"], 1)
        user = self.User._default_manager.get(mobile=mobile)
        self.Profile.objects.get(**{self.profile_config.user_field.name: user})
        self.assertIn("حساب جدید: 1", output.getvalue())
        self.assertIn("پرونده جدید: 1", output.getvalue())

    def test_validation_error_blocks_whole_commit_without_skip_invalid(self):
        valid_mobile = "09120000014"
        duplicate_mobile = valid_mobile
        excel_path = self.make_excel(
            "validation_error.xlsx",
            [
                [valid_mobile, "آزمایشی", "اول", "0084575948", "TX-VALID-001"],
                [duplicate_mobile, "آزمایشی", "دوم", "1234567806", "TX-VALID-002"],
            ],
        )

        with self.assertRaises(CommandError):
            call_command("import_lawyers", str(excel_path), "--commit", stdout=StringIO())

        # Without --skip-invalid, a validation error prevents all writes.
        self.assertFalse(self.User._default_manager.filter(mobile=valid_mobile).exists())
        self.assertFalse(
            self.Profile.objects.filter(
                **{self.profile_config.national_code_field.name: "0084575948"} ).exists())

    def test_duplicate_license_number_across_legacy_excel_headers_is_rejected(self):
        """The same official number must collide across both legacy Excel headers."""
        first_mobile = "09120000061"
        second_mobile = "09120000062"
        license_number = "LIC-MIXED-HEADER-001"
        excel_path = self.make_excel(
            "duplicate_license_across_headers.xlsx",
            [
                [first_mobile, "اول", "عضو", "3456789017", license_number, ""],
                [second_mobile, "دوم", "عضو", "2345678909", "", license_number],
            ],
            headers=HEADERS + ["case_number"],
        )

        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                stdout=StringIO(),
            )

        # A validation error without --skip-invalid must prevent every write.
        self.assertFalse(self.User._default_manager.filter(mobile=first_mobile).exists())
        self.assertFalse(self.User._default_manager.filter(mobile=second_mobile).exists())


    def test_import_saves_identity_in_member_profile(self):
        mobile = "09120000101"
        excel_path = self.make_excel(
            "member_identity.xlsx",
            [[mobile, "علی", "رضایی", "3456789017", "ID-101"]],
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=StringIO(),
        )

        user = self.User._default_manager.get(mobile=mobile)
        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )

        self.assertEqual(profile.first_name, "علی")
        self.assertEqual(profile.last_name, "رضایی")

        # Keep legacy User fields populated during the compatibility phase.
        self.assertEqual(user.first_name, "علی")
        self.assertEqual(user.last_name, "رضایی")

    def test_importing_same_excel_twice_does_not_create_duplicates(self):
        mobile = "09120000102"
        national_code = "1234567806"
        license_number = "IDEMPOTENT-102"

        excel_path = self.make_excel(
            "same_file_twice.xlsx",
            [[mobile, "مریم", "احمدی", national_code, license_number]],
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=StringIO(),
        )

        second_output = StringIO()

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=second_output,
        )

        user = self.User._default_manager.get(mobile=mobile)

        self.assertEqual(
            self.User._default_manager.filter(mobile=mobile).count(),
            1,
        )
        self.assertEqual(
            self.Profile.objects.filter(
                **{self.profile_config.user_field.name: user}
            ).count(),
            1,
        )

        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )

        self.assertEqual(profile.first_name, "مریم")
        self.assertEqual(profile.last_name, "احمدی")

        self.assertIn("حساب جدید: 0", second_output.getvalue())
        self.assertIn("پرونده جدید: 0", second_output.getvalue())

    def test_duplicate_national_code_with_different_mobiles_is_rejected(self):
        national_code = "3456789017"
        first_mobile = "09120000103"
        second_mobile = "09120000104"

        excel_path = self.make_excel(
            "duplicate_national_code.xlsx",
            [
                [first_mobile, "عضو", "اول", national_code, "NAT-103"],
                [second_mobile, "عضو", "دوم", national_code, "NAT-104"],
            ],
        )

        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                stdout=StringIO(),
            )

        self.assertFalse(
            self.User._default_manager.filter(
                mobile__in=[first_mobile, second_mobile]
            ).exists()
        )

        self.assertFalse(
            self.Profile.objects.filter(
                **{
                    self.profile_config.national_code_field.name:
                        national_code
                }
            ).exists()
        )

    def test_invalid_row_does_not_reserve_identifier_for_valid_row(self):
        invalid_mobile = "12345"
        valid_mobile = "09120000105"
        national_code = "2345678909"

        excel_path = self.make_excel(
            "invalid_row_identifier_reservation.xlsx",
            [
                [
                    invalid_mobile,
                    "ردیف",
                    "نامعتبر",
                    national_code,
                    "INVALID-105",
                ],
                [
                    valid_mobile,
                    "عضو",
                    "معتبر",
                    national_code,
                    "VALID-105",
                ],
            ],
        )

        output = StringIO()

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            "--skip-invalid",
            stdout=output,
        )

        self.assertFalse(
            self.User._default_manager.filter(
                mobile=invalid_mobile
            ).exists()
        )

        user = self.User._default_manager.get(mobile=valid_mobile)

        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )

        self.assertEqual(
            getattr(
                profile,
                self.profile_config.national_code_field.name,
            ),
            national_code,
        )

        self.assertEqual(
            self.Profile.objects.filter(
                **{
                    self.profile_config.national_code_field.name:
                        national_code
                }
            ).count(),
            1,
        )

        self.assertEqual(profile.first_name, "عضو")
        self.assertEqual(profile.last_name, "معتبر")

    def test_existing_profile_identity_is_not_overwritten_by_excel(self):
        mobile = "09120000106"

        user = self.User._default_manager.create_lawyer(
            mobile=mobile,
            first_name="نام قدیمی حساب",
            last_name="نام خانوادگی قدیمی حساب",
        )

        profile = self.Profile.objects.create(
            **{
                self.profile_config.user_field.name: user,
                self.profile_config.national_code_field.name: None,
                self.profile_config.membership_number_field.name: None,
                "first_name": "نام مرجع",
                "last_name": "نام خانوادگی مرجع",
            },
            member_type=self.Profile.MemberType.LAWYER,
        )

        excel_path = self.make_excel(
            "preserve_profile_identity.xlsx",
            [[mobile, "نام اکسل", "نام خانوادگی اکسل", "1234567806", "ID-106"]],
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=StringIO(),
        )

        profile.refresh_from_db()
        user.refresh_from_db()

        self.assertEqual(profile.first_name, "نام مرجع")
        self.assertEqual(profile.last_name, "نام خانوادگی مرجع")

        self.assertEqual(user.first_name, "نام قدیمی حساب")
        self.assertEqual(user.last_name, "نام خانوادگی قدیمی حساب")

    def make_multisheet_excel(
        self,
        filename: str,
        *,
        member_rows: list[list[object]],
        education_rows: list[list[object]],
        transfer_rows: list[list[object]],
    ) -> Path:
        """Build the current three-sheet import format for integration tests."""
        path = Path(self.temp_directory.name) / filename
        workbook = Workbook()

        members_sheet = workbook.active
        members_sheet.title = "Members"
        members_sheet.append(HEADERS)
        for row in member_rows:
            members_sheet.append(row)

        education_sheet = workbook.create_sheet("Educations")
        education_sheet.append(
            [
                "national_code",
                "degree_group",
                "degree_level",
                "field_of_study",
                "university_name",
                "graduation_date",
                "graduation_year",
                "notes",
            ]
        )
        for row in education_rows:
            education_sheet.append(row)

        transfer_sheet = workbook.create_sheet("Transfers")
        transfer_sheet.append(
            [
                "national_code",
                "source_bar_name",
                "source_province",
                "source_city",
                "destination_bar_name",
                "destination_province",
                "destination_city",
                "transfer_date",
                "decision_number",
                "decision_date",
                "notes",
            ]
        )
        for row in transfer_rows:
            transfer_sheet.append(row)

        workbook.save(path)
        workbook.close()
        return path

    def _multisheet_fixture(self, filename: str) -> tuple[Path, str, str, str]:
        """Return a one-member workbook with two education rows and one transfer."""
        mobile = "09120000081"
        national_code = "0084575948"
        membership_number = "TEST-MULTISHEET-001"

        path = self.make_multisheet_excel(
            filename,
            member_rows=[
                [mobile, "عضو", "چندشیتی", national_code, membership_number],
            ],
            education_rows=[
                [
                    national_code,
                    "دانشگاهی",
                    "bachelor",
                    "حقوق",
                    "دانشگاه همدان",
                    "1392/04/30",
                    1392,
                    "مدرک کارشناسی آزمایشی",
                ],
                [
                    national_code,
                    "دانشگاهی",
                    "master",
                    "حقوق خصوصی",
                    "دانشگاه تهران",
                    "1395/06/20",
                    1395,
                    "مدرک کارشناسی ارشد آزمایشی",
                ],
            ],
            transfer_rows=[
                [
                    national_code,
                    "کانون وکلای دادگستری مرکز",
                    "تهران",
                    "تهران",
                    "کانون وکلای دادگستری همدان",
                    "همدان",
                    "همدان",
                    "1400/03/20",
                    "TRANSFER-TEST-001",
                    "1400/03/01",
                    "انتقال آزمایشی",
                ],
            ],
        )
        return path, mobile, national_code, membership_number

    def test_multisheet_preview_reads_education_and_transfer_sheets(self):
        """Preview attaches both related sheets and converts Jalali dates."""
        from datetime import date

        excel_path, mobile, national_code, _membership_number = (
            self._multisheet_fixture("multisheet_preview.xlsx")
        )

        preview = ImportLawyersCommand().prepare_import(str(excel_path))

        self.assertEqual([], preview["issues"])
        self.assertEqual(1, len(preview["valid_records"]))

        record = preview["valid_records"][0]
        self.assertEqual(mobile, record.mobile)
        self.assertEqual(national_code, record.national_code)

        self.assertEqual(2, len(record.educations))
        self.assertEqual(1, len(record.transfers))

        self.assertEqual(
            date(2013, 7, 21),
            record.educations[0]["graduation_date"],
        )
        self.assertEqual(
            date(2016, 9, 10),
            record.educations[1]["graduation_date"],
        )
        self.assertEqual(
            date(2021, 6, 10),
            record.transfers[0]["transfer_date"],
        )
        self.assertEqual(
            date(2021, 5, 22),
            record.transfers[0]["decision_date"],
        )

        self.assertEqual(
            "کانون وکلای دادگستری مرکز",
            record.transfers[0]["source_bar"],
        )
        self.assertEqual(
            "کانون وکلای دادگستری همدان",
            record.transfers[0]["destination_bar"],
        )

        # Preview must never create the account or profile.
        self.assertFalse(self.User._default_manager.filter(mobile=mobile).exists())

    def test_multisheet_commit_is_idempotent_for_education_and_transfers(self):
        """Re-importing the same three-sheet workbook must not duplicate rows."""
        from datetime import date
        excel_path, mobile, national_code, membership_number = (
            self._multisheet_fixture("multisheet_idempotent.xlsx")
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=StringIO(),
        )
        call_command(
            "import_lawyers",
            str(excel_path),
            "--commit",
            stdout=StringIO(),
        )

        user = self.User._default_manager.get(mobile=mobile)
        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )

        self.assertEqual(
            national_code,
            getattr(profile, self.profile_config.national_code_field.name),
        )
        self.assertEqual(
            membership_number,
            getattr(profile, self.profile_config.membership_number_field.name),
        )
        self.assertEqual(2, profile.educations.count())
        self.assertEqual(1, profile.transfers.count())
        self.assertEqual(
            "کانون وکلای دادگستری مرکز",
            profile.transfers.get().source_bar,
        )
        self.assertEqual(
            "کانون وکلای دادگستری همدان",
            profile.transfers.get().destination_bar,
        )
        membership = MemberAssociationMembership.objects.get(
            member_profile=profile,
            ended_at__isnull=True,
        )
        self.assertEqual(self.association, membership.association)
        self.assertEqual(date(2021, 6, 10), membership.started_at)
        self.assertEqual(1, MemberAssociationMembership.objects.filter(
            member_profile=profile,
            ended_at__isnull=True,
        ).count())

    def test_multisheet_invalid_related_date_blocks_commit(self):
        """An invalid date in a related sheet blocks the member row at commit."""
        mobile = "09120000082"
        national_code = "1234567806"
        membership_number = "TEST-MULTISHEET-BAD-DATE"

        excel_path = self.make_multisheet_excel(
            "multisheet_invalid_date.xlsx",
            member_rows=[
                [mobile, "عضو", "تاریخ نامعتبر", national_code, membership_number],
            ],
            education_rows=[
                [
                    national_code,
                    "دانشگاهی",
                    "bachelor",
                    "حقوق",
                    "دانشگاه آزمایشی",
                    "1400/13/01",
                    1400,
                    "تاریخ نامعتبر",
                ],
            ],
            transfer_rows=[],
        )

        preview = ImportLawyersCommand().prepare_import(str(excel_path))
        self.assertTrue(preview["issues"])
        self.assertEqual([], preview["valid_records"])

        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                stdout=StringIO(),
            )

        self.assertFalse(self.User._default_manager.filter(mobile=mobile).exists())
        self.assertFalse(
            self.Profile.objects.filter(
                **{self.profile_config.national_code_field.name: national_code}
            ).exists()
        )

    def test_multisheet_orphan_related_row_is_reported(self):
        """Related rows with an unknown national code are not silently ignored."""
        mobile = "09120000083"
        national_code = "2345678909"
        unknown_national_code = "3456789017"

        excel_path = self.make_multisheet_excel(
            "multisheet_orphan.xlsx",
            member_rows=[
                [mobile, "عضو", "رکورد یتیم", national_code, "TEST-MULTISHEET-ORPHAN"],
            ],
            education_rows=[
                [
                    unknown_national_code,
                    "دانشگاهی",
                    "bachelor",
                    "حقوق",
                    "دانشگاه آزمایشی",
                    "1392/04/30",
                    1392,
                    "این کد ملی در Members وجود ندارد",
                ],
            ],
            transfer_rows=[],
        )

        preview = ImportLawyersCommand().prepare_import(str(excel_path))

        self.assertTrue(preview["issues"])
        self.assertTrue(
            any(
                "هیچ عضو معتبری" in issue["reason"]
                for issue in preview["issues"]
            ),
            preview["issues"],
        )
        # The orphan is an error in the workbook; default commit must be all-or-nothing.
        with self.assertRaises(CommandError):
            call_command(
                "import_lawyers",
                str(excel_path),
                "--commit",
                stdout=StringIO(),
            )

        self.assertFalse(self.User._default_manager.filter(mobile=mobile).exists())

    def test_management_command_can_import_trainees(self):
        mobile = "09120000091"
        excel_path = self.make_excel(
            "trainee_import.xlsx",
            [[mobile, "کارآموز", "آزمایشی", "1234567806", "TR-IMPORT-091"]],
        )

        call_command(
            "import_lawyers",
            str(excel_path),
            "--member-type=trainee",
            "--commit",
            stdout=StringIO(),
        )

        user = self.User._default_manager.get(mobile=mobile)
        profile = self.Profile.objects.get(
            **{self.profile_config.user_field.name: user}
        )
        self.assertEqual(profile.member_type, self.Profile.MemberType.TRAINEE)
        membership = MemberAssociationMembership.objects.get(
            member_profile=profile,
            ended_at__isnull=True,
        )
        self.assertEqual(self.association, membership.association)
