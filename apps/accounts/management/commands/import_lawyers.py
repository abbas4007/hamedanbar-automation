
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from apps.accounts.member_import import (
    FIRST_NAME_HEADER_NAMES,
    LAST_NAME_HEADER_NAMES,
    MEMBERSHIP_HEADER_NAMES,
    CASE_NUMBER_HEADER_NAMES,
    MOBILE_HEADER_NAMES,
    NATIONAL_CODE_HEADER_NAMES,
    ImportRecord,
    normalize_header,
    normalize_membership_number,
    normalize_case_number,
    normalize_mobile_cell,
    normalize_national_code,
    resolve_member_profile_config,
)
from apps.accounts.managers import (
    LEGACY_LAWYERS_GROUP_NAME,
    MEMBERS_GROUP_NAME,
)
from apps.accounts.member_excel_details import (
    attach_related_sheets,
    create_missing_related_rows,
    extract_profile_data,
)

try:
    from openpyxl import load_workbook
except ImportError:  # pragma: no cover
    load_workbook = None


# The default remains lawyer for backward compatibility with existing imports.
MEMBER_TYPE = "lawyer"
MEMBER_TYPE_LABELS = {"lawyer": "وکیل", "trainee": "کارآموز"}


ERROR_LABELS = {
    "incomplete": "اطلاعات ناقص",
    "invalid_mobile": "شماره موبایل نامعتبر",
    "duplicate_mobile": "شماره موبایل تکراری",
    "invalid_national_code": "کد ملی نامعتبر",
    "duplicate_national_code": "کد ملی تکراری",
    "duplicate_membership_number": "شماره پرونده/پروانه تکراری",
    "identifier_conflict": "مغایرت شماره پرونده/پروانه",
    "invalid_case_number": "شماره پرونده نامعتبر",
    "duplicate_case_number": "شماره پرونده تکراری",
    "profile_conflict": "تعارض با پرونده موجود",
    "account_conflict": "تعارض حساب کاربری",
    "database": "خطای پایگاه داده",
    "association_conflict": "تعارض در انتساب به کانون",
}


class ImportRowError(Exception):
    """A row-level business conflict detected during the write phase."""

    def __init__(self, category: str, reason: str):
        super().__init__(reason)
        self.category = category
        self.reason = reason


class Command(BaseCommand):
    help = (
        "Import member accounts and their MemberProfile records from Excel. "
        "Dry-run is the default; pass --commit to write to the database."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "excel_file",
            type=str,
            help="مسیر فایل Excel",
        )

        parser.add_argument(
            "--member-type",
            choices=tuple(MEMBER_TYPE_LABELS),
            default=MEMBER_TYPE,
            help="نوع عضو: lawyer یا trainee؛ پیش‌فرض lawyer",
        )

        parser.add_argument(
            "--sheet",
            dest="sheet_name",
            help="نام شیت اصلی؛ در صورت وجود Members به‌صورت خودکار انتخاب می‌شود.",
        )

        parser.add_argument(
            "--mobile-column",
            default=None,
            help="نام دقیق ستون موبایل برای فایل‌هایی که عنوان متفاوت دارند.",
        )

        parser.add_argument(
            "--commit",
            action="store_true",
            help="ثبت واقعی در دیتابیس",
        )

        parser.add_argument(
            "--skip-invalid",
            action="store_true",
            help="ردکردن ردیف‌های خطادار و ثبت ردیف‌های سالم؛ فقط همراه --commit",
        )

        parser.add_argument(
            "--profile-model",
            default="members.MemberProfile",
            help="Label مدل پرونده عضویت؛ پیش‌فرض members.MemberProfile",
        )

        parser.add_argument(
            "--group",
            default=MEMBERS_GROUP_NAME,
            help="گروه حساب اعضا؛ پیش‌فرض Members",
        )

        parser.add_argument(
            "--user-field",
            default=None,
            help="نام فیلد ارتباط به User",
        )

        parser.add_argument(
            "--national-code-field",
            default=None,
            help="نام فیلد کد ملی در MemberProfile",
        )

        parser.add_argument(
            "--license-number-field",
            "--membership-number-field",
            dest="membership_number_field",
            default=None,
            help="نام فیلد شماره پرونده/پروانه در MemberProfile؛ پیش‌فرض license_number",
        )

        parser.add_argument(
            "--case-number-field",
            default=None,
            help="نام فیلد شماره پرونده در MemberProfile؛ پیش‌فرض case_number",
        )

        parser.add_argument(
            "--report-csv",
            default=None,
            help="مسیر اختیاری برای ذخیره گزارش خطاها در فایل CSV",
        )

        parser.add_argument(
            "--association-code",
            default=None,
            help=(
                "کد کانون فعال برای اتصال پرونده به عضویت حرفه‌ای؛ "
                "اگر فقط یک کانون فعال وجود داشته باشد، خودکار انتخاب می‌شود."
            ),
        )

    # ------------------------------------------------------------------
    # PREVIEW / VALIDATION
    # ------------------------------------------------------------------

    def prepare_import(
        self,
        excel_file,
        *,
        sheet_name=None,
        mobile_column=None,
        profile_model="members.MemberProfile",
        user_field=None,
        national_code_field=None,
        membership_number_field=None,
        case_number_field=None,
        group_name=MEMBERS_GROUP_NAME,
        report_csv=None,
        member_type=MEMBER_TYPE,
        association_code=None,
    ):
        """Validate an Excel file without writing to the database."""

        if load_workbook is None:
            raise CommandError(
                "کتابخانه openpyxl نصب نیست؛ اجرا کن: pip install openpyxl"
            )

        profile_config = resolve_member_profile_config(
            profile_model,
            user_field_name=user_field,
            national_code_field_name=national_code_field,
            membership_number_field_name=membership_number_field,
            case_number_field_name=case_number_field,
        )

        association_id = None
        if profile_config.model._meta.label_lower == "members.memberprofile":
            from apps.organizations.member_membership_services import (
                resolve_import_association,
            )
            try:
                association_id = resolve_import_association(
                    association_code=association_code,
                ).pk
            except ValidationError as exc:
                raise CommandError(str(exc)) from exc
        elif association_code:
            raise CommandError(
                "--association-code فقط برای members.MemberProfile قابل استفاده است."
            )

        try:
            member_type_field = profile_config.model._meta.get_field(
                "member_type"
            )
        except FieldDoesNotExist as exc:
            raise CommandError(
                "مدل پرونده عضویت باید دارای فیلد member_type باشد."
            ) from exc

        allowed_member_types = {
            str(value)
            for value, label in member_type_field.flatchoices
        }

        if member_type not in MEMBER_TYPE_LABELS:
            raise CommandError("نوع عضو برای واردسازی معتبر نیست.")

        if member_type not in allowed_member_types:
            raise CommandError(
                f"مقدار {member_type!r} در choices فیلد member_type "
                "مدل پرونده عضویت تعریف نشده است."
            )

        path = Path(excel_file).expanduser()

        if not path.is_file():
            raise CommandError(f"فایل پیدا نشد: {path}")

        if path.suffix.lower() not in {".xlsx", ".xlsm"}:
            raise CommandError(
                "فقط فایل‌های .xlsx و .xlsm پشتیبانی می‌شوند؛ "
                "فایل .xls را تبدیل کن."
            )

        report_path = None

        if report_csv:
            report_path = Path(report_csv).expanduser()

            if report_path.resolve() == path.resolve():
                raise CommandError(
                    "مسیر گزارش CSV نباید با مسیر فایل Excel ورودی یکسان باشد."
                )

        records, issues, non_empty_rows = self._read_excel(
            path,
            sheet_name,
            mobile_column,
            profile_config=profile_config,
        )

        self._validate_against_database(
            records=records,
            issues=issues,
            config=profile_config,
            group_name=group_name,
            member_type_field=member_type_field,
            member_type=member_type,
        )

        invalid_row_numbers = {
            issue["row_number"]
            for issue in issues
        }

        valid_records = [
            record
            for record in records
            if record.row_number not in invalid_row_numbers
        ]

        return {
            "path": path,
            "report_path": report_path,
            "profile_config": profile_config,
            "member_type_field": member_type_field,
            "member_type": member_type,
            "association_id": association_id,
            "records": records,
            "issues": issues,
            "non_empty_rows": non_empty_rows,
            "invalid_row_numbers": invalid_row_numbers,
            "valid_records": valid_records,
        }

    # ------------------------------------------------------------------
    # DATABASE COMMIT
    # ------------------------------------------------------------------

    def commit_import(
        self,
        preview,
        *,
        skip_invalid=False,
        group_name=MEMBERS_GROUP_NAME,
    ):
        """
        Commit a previously validated import preview.

        All writes are performed transactionally.
        Database constraints are rechecked during the write phase.
        """

        profile_config = preview["profile_config"]
        member_type_field = preview["member_type_field"]
        member_type = preview.get("member_type", MEMBER_TYPE)
        if member_type not in MEMBER_TYPE_LABELS:
            raise CommandError("نوع عضو در پیش‌نمایش معتبر نیست؛ فایل را دوباره بررسی کنید.")
        valid_records = preview["valid_records"]
        issues = list(preview["issues"])

        if issues and not skip_invalid:
            raise CommandError(
                "به علت وجود ردیف‌های خطادار، هیچ تغییری ثبت نشد. "
                "پس از اصلاح فایل، دوباره اجرا کن؛ یا فقط در صورت اطمینان "
                "از صحت ردیف‌های سالم، از --skip-invalid استفاده کن."
            )

        if not valid_records:
            return {
                "committed": False,
                "created_users": 0,
                "reused_users": 0,
                "created_profiles": 0,
                "completed_profiles": 0,
                "created_memberships": 0,
                "existing_memberships": 0,
                "database_issues": [],
                "issues": issues,
            }

        User = get_user_model()
        manager = User._default_manager

        if not callable(getattr(manager, "create_lawyer", None)):
            raise CommandError(
                "CustomUserManager فاقد create_lawyer(mobile=...) است؛ "
                "برای حفظ سیاست ساخت حساب، ساخت مستقیم User انجام نشد."
            )

        created_users = 0
        reused_users = 0
        created_profiles = 0
        completed_profiles = 0
        created_memberships = 0
        existing_memberships = 0
        association_id = preview.get("association_id")
        database_issues = []

        try:
            with transaction.atomic():
                target_group, _ = Group.objects.get_or_create(
                    name=group_name
                )

                for record in valid_records:
                    try:
                        try:
                            with transaction.atomic():
                                result = self._import_one_record(
                                    record=record,
                                    manager=manager,
                                    profile_config=profile_config,
                                    target_group=target_group,
                                    member_type_field=member_type_field,
                                    member_type=member_type,
                                    association_id=association_id,
                                )

                        except IntegrityError:
                            # Retry once after rolling back the savepoint.
                            with transaction.atomic():
                                result = self._import_one_record(
                                    record=record,
                                    manager=manager,
                                    profile_config=profile_config,
                                    target_group=target_group,
                                    member_type_field=member_type_field,
                                    member_type=member_type,
                                    association_id=association_id,
                                )

                        created_users += int(result["created_user"])
                        reused_users += int(result["reused_user"])
                        created_profiles += int(result["created_profile"])
                        completed_profiles += int(
                            result["completed_profile"]
                        )
                        created_memberships += int(
                            result["created_membership"]
                        )
                        existing_memberships += int(
                            result["existing_membership"]
                        )

                    except ImportRowError as exc:
                        issue = self._database_issue(record, exc)

                        if skip_invalid:
                            database_issues.append(issue)
                            continue

                        raise CommandError(
                            f"اعتبارسنجی مجدد ردیف {record.row_number} "
                            f"ناموفق بود؛ کل عملیات بازگردانی شد. "
                            f"جزئیات: {exc.reason}"
                        ) from exc

                    except Exception as exc:
                        issue = {
                            "row_number": record.row_number,
                            "category": "database",
                            "category_label": ERROR_LABELS["database"],
                            "mobile": record.mobile,
                            "national_code": record.national_code,
                            "membership_number": record.membership_number,
                            "case_number": record.case_number,
                            "reason": f"ثبت این ردیف انجام نشد: {exc}",
                        }

                        if skip_invalid:
                            database_issues.append(issue)
                            continue

                        raise CommandError(
                            f"ثبت ردیف {record.row_number} ناموفق بود؛ "
                            f"کل عملیات بازگردانی شد. جزئیات: {exc}"
                        ) from exc

        except CommandError:
            raise

        except Exception as exc:
            raise CommandError(
                "واردسازی انجام نشد و تغییرات این اجرا بازگردانی شد. "
                f"جزئیات: {exc}"
            ) from exc

        issues.extend(database_issues)

        return {
            "committed": True,
            "created_users": created_users,
            "reused_users": reused_users,
            "created_profiles": created_profiles,
            "completed_profiles": completed_profiles,
            "created_memberships": created_memberships,
            "existing_memberships": existing_memberships,
            "database_issues": database_issues,
            "issues": issues,
        }

    # ------------------------------------------------------------------
    # MANAGEMENT COMMAND ENTRY POINT
    # ------------------------------------------------------------------

    def handle(self, *args, **options):
        if load_workbook is None:
            raise CommandError(
                "کتابخانه openpyxl نصب نیست؛ اجرا کن: pip install openpyxl"
            )

        if options["skip_invalid"] and not options["commit"]:
            raise CommandError(
                "گزینه --skip-invalid فقط همراه --commit قابل استفاده است."
            )

        preview = self.prepare_import(
            options["excel_file"],
            member_type=options["member_type"],
            sheet_name=options["sheet_name"],
            mobile_column=options["mobile_column"],
            profile_model=options["profile_model"],
            user_field=options["user_field"],
            national_code_field=options["national_code_field"],
            membership_number_field=options["membership_number_field"],
            case_number_field=options["case_number_field"],
            group_name=options["group"],
            report_csv=options["report_csv"],
            association_code=options["association_code"],
        )

        path = preview["path"]
        report_path = preview["report_path"]
        profile_config = preview["profile_config"]
        records = preview["records"]
        issues = preview["issues"]
        non_empty_rows = preview["non_empty_rows"]
        invalid_row_numbers = preview["invalid_row_numbers"]
        valid_records = preview["valid_records"]

        self.stdout.write(f"فایل: {path.name}")
        self.stdout.write(
            f"مدل پرونده: {profile_config.model._meta.label}"
        )
        self.stdout.write(
            f"نوع پرونده: {MEMBER_TYPE_LABELS[options['member_type']]}"
        )
        self.stdout.write(f"ردیف‌های داده‌دار: {non_empty_rows}")
        self.stdout.write(f"ردیف‌های آماده ثبت: {len(valid_records)}")
        self.stdout.write(
            f"ردیف‌های دارای خطا: {len(invalid_row_numbers)}"
        )

        self._print_issues(issues)

        if report_path:
            self._write_csv_report(report_path, issues)

        # Dry-run is the default.
        if not options["commit"]:
            self.stdout.write(
                self.style.WARNING(
                    "\nپیش‌نمایش تمام شد؛ هیچ تغییری در دیتابیس انجام نشد. "
                    "برای ثبت واقعی از --commit استفاده کن."
                )
            )
            return

        result = self.commit_import(
            preview,
            skip_invalid=options["skip_invalid"],
            group_name=options["group"],
        )

        if not result["committed"]:
            self.stdout.write(
                self.style.WARNING("ردیف سالمی برای ثبت وجود ندارد.")
            )
            return

        issues = result["issues"]
        database_issues = result["database_issues"]

        if database_issues:
            self._print_issues(
                database_issues,
                heading="خطاهای زمان ثبت",
            )

            if report_path:
                self._write_csv_report(report_path, issues)

        self.stdout.write(
            self.style.SUCCESS("\nواردسازی به پایان رسید.")
        )
        self.stdout.write(f"حساب جدید: {result['created_users']}")
        self.stdout.write(
            f"حساب موجودِ استفاده‌شده: {result['reused_users']}"
        )
        self.stdout.write(f"پرونده جدید: {result['created_profiles']}")
        self.stdout.write(
            f"پرونده تکمیل‌شده: {result['completed_profiles']}"
        )
        self.stdout.write(
            f"عضویت حرفه‌ای جدید در کانون: {result['created_memberships']}"
        )
        self.stdout.write(
            f"عضویت حرفه‌ای موجود و حفظ‌شده: {result['existing_memberships']}"
        )
        self.stdout.write(f"خطاهای نهایی: {len(issues)}")

    # ------------------------------------------------------------------
    # IMPORT ONE MEMBER
    # ------------------------------------------------------------------

    def _import_one_record(
        self,
        *,
        record,
        manager,
        profile_config,
        target_group,
        member_type_field,
        member_type,
        association_id=None,
    ):
        """
        Create or reuse one User + MemberProfile pair safely.

        Existing profile values are not overwritten.
        Blank profile fields can be completed from Excel.
        Education and transfer records are created only when missing.
        """

        User = get_user_model()

        user = (
            User._default_manager
            .select_for_update()
            .filter(mobile=record.mobile)
            .first()
        )

        profile = None
        created_user = False
        reused_user = False
        created_profile = False
        completed_profile = False

        # --------------------------------------------------
        # 1. Find or create the user
        # --------------------------------------------------

        if user is not None:
            profile = (
                profile_config.model.objects
                .select_for_update()
                .filter(
                    **{
                        profile_config.user_field.name: user,
                    }
                )
                .first()
            )

            recognized_member_groups = {
                MEMBERS_GROUP_NAME,
                LEGACY_LAWYERS_GROUP_NAME,
                target_group.name,
            }

            is_member_account = user.groups.filter(
                name__in=recognized_member_groups
            ).exists()

            if not is_member_account and profile is None:
                raise ImportRowError(
                    "duplicate_mobile",
                    "این شماره موبایل قبلاً به حسابی خارج از گروه وکلا "
                    "تعلق گرفته است؛ برای جلوگیری از اتصال اشتباه، "
                    "حساب استفاده نشد.",
                )

            reused_user = True

            self._assert_profile_identifiers_available(
                record,
                profile_config,
                exclude_user_id=user.pk,
            )

        else:
            self._assert_profile_identifiers_available(
                record,
                profile_config,
                exclude_user_id=None,
            )

            user = manager.create_lawyer(
                mobile=record.mobile,
                first_name=record.first_name,
                last_name=record.last_name,
            )

            created_user = True

        # --------------------------------------------------
        # 2. Validate existing member type
        # --------------------------------------------------

        if profile is not None:
            current_member_type = getattr(
                profile,
                member_type_field.name,
                None,
            )

            if current_member_type not in (None, "", member_type):
                raise ImportRowError(
                    "profile_conflict",
                    f"نوع پرونده موجود با نوع {MEMBER_TYPE_LABELS[member_type]} "
                    "در فایل واردسازی متفاوت است؛ مقدار قبلی بدون تأیید بازنویسی نشد.",
                )

        # --------------------------------------------------
        # 3. Validate existing identifiers
        # --------------------------------------------------

        if profile is not None:
            identifier_checks = [
                (
                    profile_config.national_code_field,
                    record.national_code,
                    "کد ملی",
                ),
                (
                    profile_config.membership_number_field,
                    record.membership_number,
                    "شماره پرونده/پروانه",
                ),
            ]

            if profile_config.case_number_field and record.case_number:
                identifier_checks.append(
                    (
                        profile_config.case_number_field,
                        record.case_number,
                        "شماره پرونده",
                    )
                )

            for field, incoming_value, label in identifier_checks:
                stored_value = getattr(profile, field.name, None)

                if stored_value not in (None, "", incoming_value):
                    raise ImportRowError(
                        "profile_conflict",
                        f"{label} در پرونده موجود با مقدار فایل Excel "
                        "متفاوت است؛ مقدار قبلی بازنویسی نشد.",
                    )

        # --------------------------------------------------
        # 4. Resolve canonical member identity
        # --------------------------------------------------

        identity_values = {}
        changed_user_fields = []

        for field_name, incoming_value in (
            ("first_name", record.first_name),
            ("last_name", record.last_name),
        ):
            incoming_value = (incoming_value or "").strip()

            legacy_value = (
                getattr(user, field_name, "") or ""
            ).strip()

            try:
                profile_config.model._meta.get_field(field_name)
                profile_field_exists = True
            except FieldDoesNotExist:
                profile_field_exists = False

            profile_value = ""

            if profile is not None and profile_field_exists:
                profile_value = (
                    getattr(profile, field_name, "") or ""
                ).strip()

            # Priority:
            # Existing MemberProfile -> existing User -> Excel.
            canonical_value = (
                profile_value
                or legacy_value
                or incoming_value
            )

            if profile_field_exists:
                identity_values[field_name] = canonical_value

            # Temporary compatibility with existing templates/services.
            # Existing non-empty User fields are never overwritten.
            if not legacy_value and canonical_value:
                setattr(user, field_name, canonical_value)
                changed_user_fields.append(field_name)

        if changed_user_fields:
            user.save(update_fields=changed_user_fields)

        # --------------------------------------------------
        # 5. Assign member group
        # --------------------------------------------------

        user.groups.add(target_group)

        # --------------------------------------------------
        # 6. Prepare optional profile data from Excel
        # --------------------------------------------------

        profile_data = dict(
            getattr(record, "profile_data", None) or {}
        )

        # Do not allow the extended Excel data to overwrite identity,
        # account relation, membership type, or official identifiers.
        protected_fields = {
            profile_config.user_field.name,
            profile_config.national_code_field.name,
            profile_config.membership_number_field.name,
            member_type_field.name,
            "first_name",
            "last_name",
        }

        if profile_config.case_number_field:
            protected_fields.add(profile_config.case_number_field.name)

        safe_profile_data = {}

        for field_name, value in profile_data.items():
            if field_name in protected_fields:
                continue

            try:
                profile_config.model._meta.get_field(field_name)
            except FieldDoesNotExist:
                continue

            if value in (None, ""):
                continue

            safe_profile_data[field_name] = value

        # --------------------------------------------------
        # 7. Create or update MemberProfile
        # --------------------------------------------------

        if profile is None:
            profile_values = {
                profile_config.user_field.name: user,
                profile_config.national_code_field.name: (
                    record.national_code
                ),
                profile_config.membership_number_field.name: (
                    record.membership_number
                ),
                member_type_field.name: member_type,
            }

            if profile_config.case_number_field and record.case_number:
                profile_values[
                    profile_config.case_number_field.name
                ] = record.case_number

            # Identity values and optional Excel profile data.
            profile_values.update(identity_values)
            profile_values.update(safe_profile_data)

            profile = profile_config.model(**profile_values)
            profile.full_clean()
            profile.save()

            created_profile = True

        else:
            changed_profile_fields = []

            # Fill missing identity fields only.
            for field_name, incoming_value in identity_values.items():
                current_value = (
                    getattr(profile, field_name, "") or ""
                ).strip()

                if not current_value and incoming_value:
                    setattr(
                        profile,
                        field_name,
                        incoming_value,
                    )
                    changed_profile_fields.append(field_name)

            # Fill missing optional profile fields only.
            # Existing values are deliberately preserved.
            for field_name, incoming_value in safe_profile_data.items():
                current_value = getattr(profile, field_name, None)

                if current_value in (None, ""):
                    setattr(
                        profile,
                        field_name,
                        incoming_value,
                    )
                    changed_profile_fields.append(field_name)

            # Fill missing identifiers only.
            identifier_values = [
                (
                    profile_config.national_code_field,
                    record.national_code,
                ),
                (
                    profile_config.membership_number_field,
                    record.membership_number,
                ),
            ]

            if profile_config.case_number_field and record.case_number:
                identifier_values.append(
                    (
                        profile_config.case_number_field,
                        record.case_number,
                    )
                )

            for field, incoming_value in identifier_values:
                current_value = getattr(profile, field.name, None)

                if current_value in (None, "") and incoming_value:
                    setattr(
                        profile,
                        field.name,
                        incoming_value,
                    )
                    changed_profile_fields.append(field.name)

            # Repair legacy profiles with an empty member_type.
            current_member_type = getattr(
                profile,
                member_type_field.name,
                None,
            )

            if current_member_type in (None, ""):
                setattr(
                    profile,
                    member_type_field.name,
                    member_type,
                )
                changed_profile_fields.append(member_type_field.name)

            if changed_profile_fields:
                profile.full_clean()
                profile.save(
                    update_fields=list(dict.fromkeys(changed_profile_fields))
                )
                completed_profile = True

        # --------------------------------------------------
        # 8. Create missing education and transfer records
        # --------------------------------------------------

        try:
            create_missing_related_rows(profile, record)

        except ValidationError as exc:
            raise ImportRowError(
                "incomplete",
                "اطلاعات تحصیلات یا سوابق انتقال معتبر نیست: "
                f"{exc}",
            ) from exc

        created_membership = False
        existing_membership = False
        if association_id is not None:
            from apps.organizations.member_membership_services import (
                ensure_member_association_membership,
            )
            try:
                _membership, created_membership = (
                    ensure_member_association_membership(
                        profile,
                        association_id=association_id,
                    )
                )
                existing_membership = not created_membership
            except ValidationError as exc:
                raise ImportRowError(
                    "association_conflict",
                    str(exc),
                ) from exc

        return {
            "created_user": created_user,
            "reused_user": reused_user,
            "created_profile": created_profile,
            "completed_profile": completed_profile,
            "created_membership": created_membership,
            "existing_membership": existing_membership,
        }

    # ------------------------------------------------------------------
    # IDENTIFIER CHECKS
    # ------------------------------------------------------------------

    @staticmethod
    def _assert_profile_identifiers_available(
        record,
        config,
        *,
        exclude_user_id,
    ):
        """
        Reject identifiers already owned by another MemberProfile.

        Database unique constraints remain the final protection against
        concurrent writes.
        """

        checks = (
            (
                config.national_code_field,
                record.national_code,
                "duplicate_national_code",
                "این کد ملی قبلاً در پرونده عضویت حساب دیگری ثبت شده است.",
            ),
            (
                config.membership_number_field,
                record.membership_number,
                "duplicate_membership_number",
                "این شماره پرونده/پروانه قبلاً به پرونده عضویت حساب دیگری "
                "اختصاص یافته است.",
            ),
        )

        if config.case_number_field and record.case_number:
            checks += ((
                config.case_number_field,
                record.case_number,
                "duplicate_case_number",
                "این شماره پرونده قبلاً به عضو دیگری اختصاص یافته است.",
            ),)

        for field, value, category, reason in checks:
            query = (
                config.model.objects
                .select_for_update()
                .filter(**{field.name: value})
            )

            if exclude_user_id is not None:
                query = query.exclude(
                    **{
                        config.user_attname: exclude_user_id,
                    }
                )

            if query.exists():
                raise ImportRowError(category, reason)

    # ------------------------------------------------------------------
    # EXCEL READING
    # ------------------------------------------------------------------

    def _read_excel(
        self,
        path: Path,
        sheet_name: str | None,
        mobile_column: str | None,
        *,
        profile_config,
    ):
        workbook = None
        row_iterator = None

        try:
            workbook = load_workbook(
                path,
                read_only=True,
                data_only=True,
            )

            # Select the main sheet.
            # New format: Members / Educations / Transfers
            # Old format: a single active worksheet.
            if sheet_name:
                if sheet_name not in workbook.sheetnames:
                    raise CommandError(
                        f"شیت «{sheet_name}» پیدا نشد. شیت‌های موجود: "
                        + "، ".join(workbook.sheetnames)
                    )

                worksheet = workbook[sheet_name]

            else:
                worksheet = (
                    workbook["Members"]
                    if "Members" in workbook.sheetnames
                    else workbook.active
                )

            row_iterator = worksheet.iter_rows(values_only=True)

            try:
                headers = list(next(row_iterator))
            except StopIteration as exc:
                raise CommandError("فایل Excel خالی است.") from exc

            # --------------------------------------------------
            # Find primary sheet columns
            # --------------------------------------------------

            if mobile_column:
                requested_mobile_header = normalize_header(
                    mobile_column
                )

                mobile_index = next(
                    (
                        index
                        for index, header in enumerate(headers)
                        if normalize_header(header)
                        == requested_mobile_header
                    ),
                    None,
                )

            else:
                mobile_index = self._find_column(
                    headers,
                    MOBILE_HEADER_NAMES,
                )

            indexes = {
                "mobile": mobile_index,
                "first_name": self._find_column(
                    headers,
                    FIRST_NAME_HEADER_NAMES,
                ),
                "last_name": self._find_column(
                    headers,
                    LAST_NAME_HEADER_NAMES,
                ),
                "national_code": self._find_column(
                    headers,
                    NATIONAL_CODE_HEADER_NAMES,
                ),
                "membership_number": self._find_column(
                    headers,
                    MEMBERSHIP_HEADER_NAMES,
                ),
                "case_number": self._find_column(
                    headers,
                    CASE_NUMBER_HEADER_NAMES,
                ),
            }

            missing_headers = [
                name
                for name, index in indexes.items()
                if name not in ("membership_number", "case_number")
                and index is None
            ]

            if (
                indexes["membership_number"] is None
                and indexes["case_number"] is None
            ):
                missing_headers.append("شماره پرونده/پروانه")

            if missing_headers:
                raise CommandError(
                    "ستون‌های الزامی در ردیف اول پیدا نشدند: "
                    + "، ".join(missing_headers)
                    + ". قالب فایل باید شامل شماره موبایل، نام، "
                    "نام خانوادگی، کد ملی و یکی از ستون‌های شماره "
                    "پرونده/پروانه یا شماره عضویت باشد؛ در صورت وجود "
                    "هر دو، مقادیر باید برابر باشند."
                )

            records: list[ImportRecord] = []
            issues: list[dict[str, Any]] = []

            seen_mobiles: dict[str, int] = {}
            seen_national_codes: dict[str, int] = {}
            seen_memberships: dict[str, int] = {}
            seen_case_numbers: dict[str, int] = {}

            non_empty_rows = 0

            # --------------------------------------------------
            # Read Members sheet
            # --------------------------------------------------

            for row_number, row in enumerate(row_iterator, start=2):
                values = list(row)

                if not any(value not in (None, "") for value in values):
                    continue

                non_empty_rows += 1
                row_issues = []

                raw_values = {
                    key: (
                        values[index]
                        if index is not None and index < len(values)
                        else None
                    )
                    for key, index in indexes.items()
                }

                # Parse extra MemberProfile fields.
                profile_data, profile_data_errors = extract_profile_data(
                    headers,
                    values,
                    profile_config.model,
                )

                for error in profile_data_errors:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "incomplete",
                            error,
                            raw_values,
                        )
                    )

                # Required values.
                missing = [
                    label
                    for key, label in (
                        ("mobile", "شماره موبایل"),
                        ("first_name", "نام"),
                        ("last_name", "نام خانوادگی"),
                        ("national_code", "کد ملی"),
                    )
                    if (
                        raw_values[key] is None
                        or str(raw_values[key]).strip() == ""
                    )
                ]

                if (
                    raw_values["membership_number"] in (None, "")
                    and raw_values["case_number"] in (None, "")
                ):
                    missing.append("شماره پرونده/پروانه")

                if missing:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "incomplete",
                            "فیلدهای ضروری خالی هستند: "
                            + "، ".join(missing),
                            raw_values,
                        )
                    )

                mobile = ""
                national_code = ""
                membership_number = ""
                case_number = ""

                # Normalize mobile.
                try:
                    if raw_values["mobile"] not in (None, ""):
                        mobile = normalize_mobile_cell(
                            raw_values["mobile"]
                        )
                except (ValueError, TypeError) as exc:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "invalid_mobile",
                            str(exc),
                            raw_values,
                        )
                    )

                # Normalize national code.
                try:
                    if raw_values["national_code"] not in (None, ""):
                        national_code = normalize_national_code(
                            raw_values["national_code"]
                        )
                except (ValueError, TypeError) as exc:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "invalid_national_code",
                            str(exc),
                            raw_values,
                        )
                    )

                # Normalize membership/license number.
                try:
                    if raw_values["membership_number"] not in (None, ""):
                        membership_number = normalize_membership_number(
                            raw_values["membership_number"]
                        )
                except (ValueError, TypeError) as exc:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "incomplete",
                            str(exc),
                            raw_values,
                        )
                    )

                # Normalize case number.
                try:
                    if raw_values["case_number"] not in (None, ""):
                        case_number = normalize_case_number(
                            raw_values["case_number"]
                        )
                except (ValueError, TypeError) as exc:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "invalid_case_number",
                            str(exc),
                            raw_values,
                        )
                    )

                # If both columns exist, they must match.
                if (
                    membership_number
                    and case_number
                    and membership_number != case_number
                ):
                    row_issues.append(
                        self._issue(
                            row_number,
                            "identifier_conflict",
                            "ستون‌های شماره پروانه/عضویت و شماره پرونده "
                            "برای این ردیف مقدار متفاوت دارند.",
                            raw_values,
                            membership_number=membership_number,
                            case_number=case_number,
                        )
                    )

                elif not membership_number and case_number:
                    # Old case-number header is an alias for the official
                    # membership identifier.
                    membership_number = case_number

                first_name = (
                    ""
                    if raw_values["first_name"] is None
                    else str(raw_values["first_name"]).strip()
                )

                last_name = (
                    ""
                    if raw_values["last_name"] is None
                    else str(raw_values["last_name"]).strip()
                )

                # Duplicate mobile inside this workbook.
                if mobile and mobile in seen_mobiles:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "duplicate_mobile",
                            (
                                f"شماره موبایل در ردیف "
                                f"{seen_mobiles[mobile]} نیز ثبت شده است."
                            ),
                            raw_values,
                            mobile=mobile,
                        )
                    )

                # Duplicate national code inside this workbook.
                if national_code and national_code in seen_national_codes:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "duplicate_national_code",
                            (
                                f"کد ملی در ردیف "
                                f"{seen_national_codes[national_code]} "
                                "نیز ثبت شده است."
                            ),
                            raw_values,
                            mobile=mobile,
                            national_code=national_code,
                        )
                    )

                # Duplicate membership number inside this workbook.
                if (
                    membership_number
                    and membership_number in seen_memberships
                ):
                    row_issues.append(
                        self._issue(
                            row_number,
                            "duplicate_membership_number",
                            (
                                f"شماره پرونده/پروانه در ردیف "
                                f"{seen_memberships[membership_number]} "
                                "نیز ثبت شده است."
                            ),
                            raw_values,
                            mobile=mobile,
                            membership_number=membership_number,
                        )
                    )

                # Duplicate case number inside this workbook.
                if case_number and case_number in seen_case_numbers:
                    row_issues.append(
                        self._issue(
                            row_number,
                            "duplicate_case_number",
                            (
                                f"شماره پرونده در ردیف "
                                f"{seen_case_numbers[case_number]} "
                                "نیز ثبت شده است."
                            ),
                            raw_values,
                            mobile=mobile,
                            case_number=case_number,
                        )
                    )

                issues.extend(row_issues)

                if not row_issues:
                    records.append(
                        ImportRecord(
                            row_number=row_number,
                            mobile=mobile,
                            first_name=first_name,
                            last_name=last_name,
                            national_code=national_code,
                            membership_number=membership_number,
                            case_number=case_number,
                            profile_data=profile_data,
                        )
                    )

                    # Reserve identifiers only after the entire row
                    # has passed validation and duplicate checks.
                    if mobile:
                        seen_mobiles[mobile] = row_number

                    if national_code:
                        seen_national_codes[national_code] = row_number

                    if membership_number:
                        seen_memberships[membership_number] = row_number

                    if case_number:
                        seen_case_numbers[case_number] = row_number

            # --------------------------------------------------
            # Read Educations and Transfers sheets
            # --------------------------------------------------
            #
            # These sheets are linked to Members using national_code.
            # The helper validates related rows and attaches them to
            # ImportRecord.educations / ImportRecord.transfers.
            #
            # It must run before workbook.close().
            #
            # The primary worksheet title is passed so the helper does
            # not treat Members as a related sheet.
            # --------------------------------------------------

            related_issues = attach_related_sheets(
                workbook,
                records,
                profile_config.model,
                primary_sheet_name = worksheet.title,
            )

            issues.extend(related_issues)

            return records, issues, non_empty_rows

        finally:
            # In read-only mode openpyxl keeps the worksheet XML stream
            # open while its row generator is suspended. Close the
            # generator before the workbook so Windows can release XLSX.
            try:
                if row_iterator is not None:
                    close_iterator = getattr(row_iterator, "close", None)

                    if callable(close_iterator):
                        close_iterator()

            finally:
                if workbook is not None:
                    workbook.close()

    # ------------------------------------------------------------------
    # EXCEL HELPERS
    # ------------------------------------------------------------------

    @staticmethod
    def _find_column(headers, accepted_names):
        accepted = {
            normalize_header(name)
            for name in accepted_names
        }

        for index, value in enumerate(headers):
            if normalize_header(value) in accepted:
                return index

        return None

    @staticmethod
    def _issue(
        row_number,
        category,
        reason,
        raw_values=None,
        **normalized,
    ):
        raw_values = raw_values or {}

        return {
            "row_number": row_number,
            "category": category,
            "category_label": ERROR_LABELS[category],
            "mobile": (
                normalized.get("mobile")
                or raw_values.get("mobile")
                or ""
            ),
            "national_code": (
                normalized.get("national_code")
                or raw_values.get("national_code")
                or ""
            ),
            "membership_number": (
                normalized.get("membership_number")
                or raw_values.get("membership_number")
                or ""
            ),
            "case_number": (
                normalized.get("case_number")
                or raw_values.get("case_number")
                or ""
            ),
            "reason": reason,
        }

    @staticmethod
    def _database_issue(record, exc):
        return {
            "row_number": record.row_number,
            "category": exc.category,
            "category_label": ERROR_LABELS[exc.category],
            "mobile": record.mobile,
            "national_code": record.national_code,
            "membership_number": record.membership_number,
            "case_number": record.case_number,
            "reason": exc.reason,
        }

    # ------------------------------------------------------------------
    # DATABASE VALIDATION
    # ------------------------------------------------------------------

    def _validate_against_database(
        self,
        *,
        records,
        issues,
        config,
        group_name,
        member_type_field,
        member_type,
    ):
        """
        Validate imported records against existing database data.

        Existing profiles with an empty member_type are repairable.
        Existing profiles with a different non-empty type are conflicts.
        """

        if not records:
            return

        User = get_user_model()

        mobiles = [
            record.mobile
            for record in records
        ]

        existing_users = list(
            User._default_manager
            .filter(mobile__in=mobiles)
            .prefetch_related("groups")
        )

        users_by_mobile = {
            user.mobile: user
            for user in existing_users
        }

        existing_user_ids = [
            user.pk
            for user in existing_users
        ]

        profiles = (
            list(
                config.model.objects.filter(
                    **{
                        f"{config.user_field.name}__in": existing_user_ids,
                    }
                )
            )
            if existing_user_ids
            else []
        )

        profiles_by_user_id = {
            getattr(profile, config.user_attname): profile
            for profile in profiles
        }

        national_codes = [
            record.national_code
            for record in records
        ]

        membership_numbers = [
            record.membership_number
            for record in records
        ]

        case_numbers = [
            record.case_number
            for record in records
            if record.case_number
        ]

        national_matches = list(
            config.model.objects.filter(
                **{
                    f"{config.national_code_field.name}__in": national_codes,
                }
            )
        )

        membership_matches = list(
            config.model.objects.filter(
                **{
                    f"{config.membership_number_field.name}__in": (
                        membership_numbers
                    ),
                }
            )
        )

        case_matches = (
            list(
                config.model.objects.filter(
                    **{
                        f"{config.case_number_field.name}__in": case_numbers
                    }
                )
            )
            if config.case_number_field and case_numbers
            else []
        )

        national_owner = {}

        for profile in national_matches:
            key = str(
                getattr(profile, config.national_code_field.name)
            )

            national_owner.setdefault(key, set()).add(
                getattr(profile, config.user_attname)
            )

        membership_owner = {}

        for profile in membership_matches:
            key = str(
                getattr(profile, config.membership_number_field.name)
            )

            membership_owner.setdefault(key, set()).add(
                getattr(profile, config.user_attname)
            )

        case_owner = {}

        if config.case_number_field:
            for profile in case_matches:
                key = str(
                    getattr(profile, config.case_number_field.name)
                )

                case_owner.setdefault(key, set()).add(
                    getattr(profile, config.user_attname)
                )

        recognized_member_groups = {
            MEMBERS_GROUP_NAME,
            LEGACY_LAWYERS_GROUP_NAME,
            group_name,
        }

        for record in records:
            row_has_issue = False

            user = users_by_mobile.get(record.mobile)

            profile = (
                profiles_by_user_id.get(user.pk)
                if user
                else None
            )

            if user:
                group_names = {
                    group.name
                    for group in user.groups.all()
                }

                is_member_account = bool(
                    group_names.intersection(recognized_member_groups)
                )

                if not is_member_account and profile is None:
                    issues.append(
                        {
                            "row_number": record.row_number,
                            "category": "duplicate_mobile",
                            "category_label": ERROR_LABELS[
                                "duplicate_mobile"
                            ],
                            "mobile": record.mobile,
                            "national_code": record.national_code,
                            "membership_number": record.membership_number,
                            "case_number": record.case_number,
                            "reason": (
                                "این شماره موبایل قبلاً به حسابی خارج "
                                "از گروه وکلا تعلق گرفته است؛ برای "
                                "جلوگیری از اتصال اشتباه، حساب استفاده نشد."
                            ),
                        }
                    )

                    row_has_issue = True

                else:
                    record.user = user
                    record.profile = profile

            # Check national code ownership.
            national_owners = national_owner.get(
                record.national_code,
                set(),
            )

            if national_owners - ({user.pk} if user else set()):
                issues.append(
                    {
                        "row_number": record.row_number,
                        "category": "duplicate_national_code",
                        "category_label": ERROR_LABELS[
                            "duplicate_national_code"
                        ],
                        "mobile": record.mobile,
                        "national_code": record.national_code,
                        "membership_number": record.membership_number,
                        "case_number": record.case_number,
                        "reason": (
                            "این کد ملی قبلاً در پرونده عضویت حساب "
                            "دیگری ثبت شده است."
                        ),
                    }
                )

                row_has_issue = True

            # Check membership number ownership.
            membership_owners = membership_owner.get(
                record.membership_number,
                set(),
            )

            if membership_owners - ({user.pk} if user else set()):
                issues.append(
                    {
                        "row_number": record.row_number,
                        "category": "duplicate_membership_number",
                        "category_label": ERROR_LABELS[
                            "duplicate_membership_number"
                        ],
                        "mobile": record.mobile,
                        "national_code": record.national_code,
                        "membership_number": record.membership_number,
                        "case_number": record.case_number,
                        "reason": (
                            "این شماره پرونده/پروانه قبلاً به پرونده "
                            "عضویت حساب دیگری اختصاص یافته است."
                        ),
                    }
                )

                row_has_issue = True

            # Check case number ownership.
            case_owners = case_owner.get(
                record.case_number,
                set(),
            )

            if (
                record.case_number
                and case_owners - ({user.pk} if user else set())
            ):
                issues.append(
                    {
                        "row_number": record.row_number,
                        "category": "duplicate_case_number",
                        "category_label": ERROR_LABELS[
                            "duplicate_case_number"
                        ],
                        "mobile": record.mobile,
                        "national_code": record.national_code,
                        "membership_number": record.membership_number,
                        "case_number": record.case_number,
                        "reason": (
                            "این شماره پرونده قبلاً به عضو دیگری "
                            "اختصاص یافته است."
                        ),
                    }
                )

                row_has_issue = True

            if profile is not None:
                # Do not convert an existing trainee profile into a lawyer.
                stored_member_type = getattr(
                    profile,
                    member_type_field.name,
                    None,
                )

                if stored_member_type not in (None, "", member_type):
                    issues.append(
                        {
                            "row_number": record.row_number,
                            "category": "profile_conflict",
                            "category_label": ERROR_LABELS[
                                "profile_conflict"
                            ],
                            "mobile": record.mobile,
                            "national_code": record.national_code,
                            "membership_number": record.membership_number,
                            "case_number": record.case_number,
                            "reason": (
                                f"نوع پرونده موجود با نوع {MEMBER_TYPE_LABELS[member_type]} در فایل واردسازی متفاوت است؛ مقدار قبلی بازنویسی نخواهد شد."
                            ),
                        }
                    )

                    row_has_issue = True

                # Never overwrite existing non-empty identifiers.
                profile_identifier_checks = [
                    (
                        config.national_code_field,
                        record.national_code,
                        "کد ملی",
                    ),
                    (
                        config.membership_number_field,
                        record.membership_number,
                        "شماره پرونده/پروانه",
                    ),
                ]

                if config.case_number_field and record.case_number:
                    profile_identifier_checks.append(
                        (
                            config.case_number_field,
                            record.case_number,
                            "شماره پرونده",
                        )
                    )

                for field, incoming, label in profile_identifier_checks:
                    stored = getattr(profile, field.name, None)

                    if stored not in (None, "", incoming):
                        issues.append(
                            {
                                "row_number": record.row_number,
                                "category": "profile_conflict",
                                "category_label": ERROR_LABELS[
                                    "profile_conflict"
                                ],
                                "mobile": record.mobile,
                                "national_code": record.national_code,
                                "membership_number": record.membership_number,
                                "case_number": record.case_number,
                                "reason": (
                                    f"{label} در پرونده موجود با مقدار "
                                    "Excel متفاوت است؛ مقدار قبلی بدون "
                                    "تأیید بازنویسی نشد."
                                ),
                            }
                        )

                        row_has_issue = True

            if row_has_issue:
                record.user = None
                record.profile = None

    # ------------------------------------------------------------------
    # ERROR REPORTING
    # ------------------------------------------------------------------

    def _print_issues(
        self,
        issues,
        heading="گزارش خطاها",
    ):
        if not issues:
            self.stdout.write(
                self.style.SUCCESS("هیچ خطایی پیدا نشد.")
            )
            return

        self.stdout.write(
            self.style.WARNING(f"\n{heading}:")
        )

        categories = {}

        for issue in issues:
            categories.setdefault(
                issue["category"],
                [],
            ).append(issue)

        for category, category_issues in categories.items():
            self.stdout.write(
                self.style.WARNING(
                    f"\n{ERROR_LABELS.get(category, category)} "
                    f"({len(category_issues)} مورد)"
                )
            )

            for issue in category_issues[:100]:
                self.stdout.write(
                    f"  ردیف {issue['row_number']}: {issue['reason']}"
                )

            if len(category_issues) > 100:
                self.stdout.write(
                    f"  ... و {len(category_issues) - 100} مورد دیگر"
                )

    @staticmethod
    def _write_csv_report(path, issues):
        """
        Write an import error report.

        This file can contain personal information and must be stored
        in a protected location, not committed to source control.
        """

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with path.open(
            "w",
            encoding="utf-8-sig",
            newline="",
        ) as file:
            writer = csv.DictWriter(
                file,
                fieldnames=[
                    "row_number",
                    "category",
                    "category_label",
                    "mobile",
                    "national_code",
                    "membership_number",
                    "case_number",
                    "reason",
                ],
            )

            writer.writeheader()
            writer.writerows(issues)
