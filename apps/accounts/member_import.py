"""Shared helpers for importing and backfilling bar-association members.

This module deliberately resolves MemberProfile fields from Django's model
metadata. That keeps the commands compatible with the existing members app
without cloning or redefining its model.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from numbers import Integral, Real
from typing import Any

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError

from .utils import normalize_mobile


PERSIAN_ARABIC_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)

MOBILE_HEADER_NAMES = {
    "mobile", "mobilenumber", "phone", "phonenumber", "cellphone",
    # After normalize_header(), "شماره موبایل" becomes "شمارهموبایل".
    "شمارهموبایل", "شمارهتلفنهمراه", "تلفنهمراه", "شمارههمراه", "شمارهتماس",
    "شمارهتلفن", "موبایل", "موبايل", "تلفن", "شمارهتماسهمراه",
}
FIRST_NAME_HEADER_NAMES = {
    "firstname", "givenname", "name", "نام", "ناموکیل", "نامعضو",
}
LAST_NAME_HEADER_NAMES = {
    "lastname", "familyname", "surname", "نامخانوادگی", "فامیلی",
}
NATIONAL_CODE_HEADER_NAMES = {
    "nationalcode", "nationalid", "codemelli", "code_melli",
    "کدملی", "شمارهملی", "شناسهملی", "کدشناساییملی",
}
MEMBERSHIP_HEADER_NAMES = {
    "membershipnumber", "membernumber", "membershipno", "memberno",
    "membershipid", "memberid", "barassociationnumber", "lawyernumber",
    "شمارهعضویت", "شمارهپروانه", "شمارهپروانهوکالت", "شمارهوکالت",
    "شمارهعضو",
"licensenumber",
}
CASE_NUMBER_HEADER_NAMES = {
    "casenumber", "caseno", "caseid", "filenumber", "fileno",
    "dossiernumber", "membercasenumber", "membershipcasenumber",
    "شمارهپرونده", "شمارهپروندهکانون", "شمارهپروندهعضویت",
    "کدپرونده", "شناسهپرونده",
}

PROFILE_FIELD_CANDIDATES = {
    "national_code": (
        "national_code", "national_id", "codemelli", "code_melli",
        "identity_code", "personal_code",
    ),
    "membership_number": (
        "license_number", "membership_number", "member_number",
        "membership_no", "member_no", "membership_id", "member_id",
        "bar_number", "lawyer_number", "registration_number",
    ),
    "case_number": (
        "case_number", "case_no", "case_id", "file_number", "file_no",
        "dossier_number", "member_case_number",
    ),
}
USER_RELATION_CANDIDATES = ("user", "account", "auth_user")


@dataclass(frozen=True)
class MemberProfileConfig:
    model: Any
    user_field: Any
    national_code_field: Any
    membership_number_field: Any
    case_number_field: Any | None = None

    @property
    def user_attname(self) -> str:
        return self.user_field.attname


@dataclass
class ImportRecord:
    row_number: int
    mobile: str
    first_name: str
    last_name: str
    national_code: str
    membership_number: str
    case_number: str = ""
    user: Any = None
    profile: Any = None

    # اطلاعات تکمیلی پرونده عضو از شیت Members
    profile_data: dict[str, Any] = field(default_factory=dict)

    # سوابق تحصیلی از شیت Educations
    educations: list[dict[str, Any]] = field(default_factory=list)

    # سوابق انتقال از شیت Transfers
    transfers: list[dict[str, Any]] = field(default_factory=list)


def normalize_header(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().translate(PERSIAN_ARABIC_DIGITS)
    text = text.replace("ي", "ی").replace("ك", "ک").replace("‌", "")
    return re.sub(r"[\s_\-./\\()]+", "", text).lower()


def clean_cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, Integral):
        return str(int(value))
    if isinstance(value, Real):
        if float(value).is_integer():
            return str(int(value))
    return str(value).strip().translate(PERSIAN_ARABIC_DIGITS)


def normalize_national_code(value: Any) -> str:
    """Normalize and validate a 10-digit Iranian national identity code."""
    if value is None or isinstance(value, bool):
        raise ValueError("کد ملی وارد نشده یا مقدار آن معتبر نیست")

    raw = clean_cell_text(value)
    digits = "".join(
        str(unicodedata.decimal(char))
        for char in raw
        if char.isdecimal()
    )
    if not digits:
        raise ValueError("کد ملی فاقد رقم است")

    # Excel commonly removes one or two leading zeroes when a national code
    # is stored as a number. Restore the width for numeric cells only.
    if isinstance(value, (Integral, Real)) and not isinstance(value, bool) and 1 <= len(digits) < 10:
        digits = digits.zfill(10)

    if len(digits) != 10:
        raise ValueError("کد ملی باید دقیقاً ۱۰ رقم باشد")
    if len(set(digits)) == 1:
        raise ValueError("کد ملی نمی‌تواند از یک رقم تکراری تشکیل شده باشد")

    checksum = sum(int(digits[index]) * (10 - index) for index in range(9)) % 11
    expected = checksum if checksum < 2 else 11 - checksum
    if int(digits[-1]) != expected:
        raise ValueError("رقم کنترل کد ملی معتبر نیست")

    return digits


def normalize_membership_number(value: Any) -> str:
    """Normalize a membership number while preserving meaningful separators."""
    if value is None or isinstance(value, bool):
        raise ValueError("شماره عضویت وارد نشده یا مقدار آن معتبر نیست")
    normalized = clean_cell_text(value)
    normalized = re.sub(r"\s+", "", normalized).strip()
    if not normalized:
        raise ValueError("شماره عضویت خالی است")
    if len(normalized) > 64:
        raise ValueError("شماره عضویت بیش از حد طولانی است")
    return normalized


def normalize_case_number(value: Any) -> str:
    """Normalize the legacy case-number header as an official license number."""
    if value is None or isinstance(value, bool):
        raise ValueError("شماره پرونده/پروانه وارد نشده یا مقدار آن معتبر نیست")
    normalized = clean_cell_text(value)
    normalized = re.sub(r"\s+", "", normalized).strip()
    if not normalized:
        raise ValueError("شماره پرونده/پروانه خالی است")
    if len(normalized) > 64:
        raise ValueError("شماره پرونده/پروانه بیش از ۶۴ نویسه است")
    return normalized


def normalize_mobile_cell(value: Any) -> str:
    if value is None or isinstance(value, bool):
        raise ValueError("شماره موبایل خالی است یا مقدار معتبری نیست")
    raw = clean_cell_text(value)
    try:
        normalized = normalize_mobile(raw)
    except (ValidationError, TypeError, ValueError) as exc:
        raise ValueError("فرمت شماره معتبر نیست؛ باید مانند 09123456789 باشد") from exc
    if not normalized:
        raise ValueError("شماره موبایل خالی است")
    return normalized


def _field_by_override_or_candidates(model, override: str | None, candidates: tuple[str, ...], label: str):
    if override:
        try:
            return model._meta.get_field(override)
        except Exception as exc:
            raise CommandError(
                f"فیلد تعیین‌شده برای {label} یعنی «{override}» در مدل "
                f"{model._meta.label} پیدا نشد."
            ) from exc

    candidate_set = {name.lower() for name in candidates}
    for field in model._meta.get_fields():
        if getattr(field, "concrete", False) and field.name.lower() in candidate_set:
            return field
    return None


def resolve_member_profile_config(
    model_label: str = "members.MemberProfile",
    *,
    user_field_name: str | None = None,
    national_code_field_name: str | None = None,
    membership_number_field_name: str | None = None,
    case_number_field_name: str | None = None,
    require_identifiers: bool = True,
) -> MemberProfileConfig:
    """Resolve the existing MemberProfile model and its key fields."""
    try:
        app_label, model_name = model_label.split(".", 1)
        profile_model = apps.get_model(app_label, model_name)
    except (ValueError, LookupError) as exc:
        raise CommandError(
            f"مدل «{model_label}» پیدا نشد. مقدار پیش‌فرض members.MemberProfile است؛ "
            "با --profile-model نام درست مدل را مشخص کن."
        ) from exc

    if profile_model is None:
        raise CommandError(f"مدل «{model_label}» در INSTALLED_APPS ثبت نشده است.")

    User = get_user_model()
    if user_field_name:
        try:
            user_field = profile_model._meta.get_field(user_field_name)
        except Exception as exc:
            raise CommandError(
                f"فیلد ارتباط کاربر «{user_field_name}» در {model_label} پیدا نشد."
            ) from exc
    else:
        user_field = None
        for field in profile_model._meta.get_fields():
            if (
                getattr(field, "concrete", False)
                and getattr(field, "is_relation", False)
                and (getattr(field, "many_to_one", False) or getattr(field, "one_to_one", False))
                and field.related_model == User
                and field.name in USER_RELATION_CANDIDATES
            ):
                user_field = field
                break
        if user_field is None:
            for field in profile_model._meta.get_fields():
                if (
                    getattr(field, "concrete", False)
                    and getattr(field, "is_relation", False)
                    and (getattr(field, "many_to_one", False) or getattr(field, "one_to_one", False))
                    and field.related_model == User
                ):
                    user_field = field
                    break

    if user_field is None or not getattr(user_field, "is_relation", False) or user_field.related_model != User:
        raise CommandError(
            f"در مدل {model_label} فیلد ForeignKey/OneToOne به User پیدا نشد. "
            "فیلد ارتباط باید به AUTH_USER_MODEL اشاره کند."
        )
    if not (getattr(user_field, "one_to_one", False) or getattr(user_field, "unique", False)):
        raise CommandError(
            f"فیلد «{user_field.name}» در {model_label} یکتا نیست. برای جلوگیری از "
            "ایجاد چند پرونده برای یک حساب، ارتباط باید OneToOneField یا unique باشد."
        )

    national_field = _field_by_override_or_candidates(
        profile_model, national_code_field_name,
        PROFILE_FIELD_CANDIDATES["national_code"], "کد ملی",
    )
    if membership_number_field_name:
        membership_field = _field_by_override_or_candidates(
            profile_model, membership_number_field_name,
            PROFILE_FIELD_CANDIDATES["membership_number"], "شماره پرونده/پروانه",
        )
    else:
        try:
            membership_field = profile_model._meta.get_field("license_number")
        except Exception:
            membership_field = _field_by_override_or_candidates(
                profile_model, None,
                PROFILE_FIELD_CANDIDATES["membership_number"], "شماره پرونده/پروانه",
            )

    # A separate case number is no longer part of the business model. Only
    # honor an explicit override for a nonstandard external profile model.
    case_field = (
        _field_by_override_or_candidates(
            profile_model, case_number_field_name,
            PROFILE_FIELD_CANDIDATES["case_number"], "شماره پرونده",
        )
        if case_number_field_name
        else None
    )

    missing = []
    if national_field is None:
        missing.append("کد ملی (مثلاً national_code)")
    if membership_field is None:
        missing.append("شماره پرونده/پروانه (مثلاً license_number)")
    if missing and require_identifiers:
        concrete_fields = ", ".join(
            field.name for field in profile_model._meta.concrete_fields
        )
        raise CommandError(
            f"فیلدهای لازم در {model_label} پیدا نشد: {' و '.join(missing)}. "
            f"فیلدهای فعلی مدل: {concrete_fields}. "
            "در صورت تفاوت نام، از گزینه‌های --national-code-field و "
            "--membership-number-field استفاده کن."
        )

    return MemberProfileConfig(
        model=profile_model,
        user_field=user_field,
        national_code_field=national_field,
        membership_number_field=membership_field,
        case_number_field=case_field,
    )


def profile_user_id(profile: Any, config: MemberProfileConfig) -> Any:
    return getattr(profile, config.user_attname)


def profile_identifier_value(profile: Any, field: Any) -> str:
    value = getattr(profile, field.name, None)
    return "" if value is None else str(value).strip()
