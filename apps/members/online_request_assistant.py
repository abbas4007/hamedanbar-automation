from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils import timezone
import jdatetime


def _normalise_digits(value: str) -> str:
    table = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return value.translate(table)


def validate_template_answers(template, raw_data) -> dict:
    """Validate only the declared template fields; never trust browser JSON."""
    if isinstance(raw_data, str):
        try:
            data = json.loads(raw_data or "{}")
        except (TypeError, ValueError) as exc:
            raise ValidationError("پاسخ‌های فرم اختصاصی قابل خواندن نیست.") from exc
    else:
        data = raw_data
    if not isinstance(data, dict):
        raise ValidationError("ساختار پاسخ‌های فرم اختصاصی معتبر نیست.")

    schema = template.fields_schema or []
    if not isinstance(schema, list):
        raise ValidationError("ساختار فیلدهای قالب معتبر نیست.")
    allowed = {item.get("name") for item in schema if isinstance(item, dict)}
    unknown = set(data) - allowed
    if unknown:
        raise ValidationError("یک یا چند فیلد ناشناخته در فرم ارسال شده است.")

    cleaned = {}
    errors = []
    for item in schema:
        if not isinstance(item, dict):
            errors.append("تعریف یکی از فیلدهای قالب معتبر نیست.")
            continue
        name = item.get("name")
        label = item.get("label") or name
        kind = item.get("type", "text")
        required = bool(item.get("required", False))
        value = data.get(name, "")

        if kind == "checkbox":
            checked = value is True or str(value).strip().lower() in {"1", "true", "yes", "on"}
            if required and not checked:
                errors.append(f"تأیید گزینه «{label}» الزامی است.")
            cleaned[name] = checked
            continue

        value = "" if value is None else str(value).strip()
        if required and not value:
            errors.append(f"تکمیل فیلد «{label}» الزامی است.")
            cleaned[name] = ""
            continue
        if not value:
            cleaned[name] = ""
            continue
        if len(value) > 5000:
            errors.append(f"مقدار فیلد «{label}» بیش از حد طولانی است.")
            continue

        if kind == "number":
            try:
                number = Decimal(_normalise_digits(value).replace(",", "").replace("٬", ""))
                if not number.is_finite() or number < 0:
                    raise InvalidOperation
                cleaned[name] = format(number, "f")
            except (InvalidOperation, ValueError):
                errors.append(f"مقدار فیلد «{label}» باید عدد معتبر و غیرمنفی باشد.")
                continue
        elif kind == "date":
            try:
                from apps.secretariat.jalali_forms import JalaliDateField
                JalaliDateField().clean(_normalise_digits(value))
            except ImportError:
                if not re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", _normalise_digits(value)):
                    errors.append(f"تاریخ فیلد «{label}» معتبر نیست.")
                    continue
            except ValidationError:
                errors.append(f"تاریخ فیلد «{label}» معتبر نیست.")
                continue
            cleaned[name] = value
        elif kind == "select":
            options = item.get("options") or []
            allowed_values = {
                option.get("value") for option in options if isinstance(option, dict)
            }
            if value not in allowed_values:
                errors.append(f"گزینه انتخاب‌شده برای «{label}» معتبر نیست.")
                continue
            cleaned[name] = value
        elif kind in {"text", "textarea"}:
            cleaned[name] = value
        else:
            errors.append(f"نوع فیلد «{label}» پشتیبانی نمی‌شود.")

    if getattr(template, "code", None) == "contact_information_change" and not any(
        str(cleaned.get(name) or "").strip()
        for name in ("new_office_address", "new_fixed_phone", "new_mobile")
    ):
        errors.append("برای ثبت تغییرات، دست‌کم یکی از موارد نشانی دفتر، تلفن ثابت یا شماره همراه جدید را وارد کنید.")

    if errors:
        raise ValidationError(errors)
    return cleaned


def build_template_payload(templates) -> dict:
    payload = {}
    for template in templates:
        payload[template.code] = {
            "code": template.code,
            "title": template.title,
            "description": template.description,
            "default_subject": template.default_subject,
            "body_template": template.body_template,
            "fields_schema": template.fields_schema or [],
            "required_documents": template.required_documents or [],
            "version": template.version,
        }
    return payload


def build_member_template_context(profile) -> dict:
    user = profile.user
    full_name = (
                    f"{(profile.first_name or '').strip()} "
                    f"{(profile.last_name or '').strip()}"
                ).strip() or user.get_username()
    today = jdatetime.date.fromgregorian(date=timezone.localdate()).strftime("%Y/%m/%d")
    return {
        "member": {
            "full_name": full_name,
            "license_number": str(getattr(profile, "license_number", "") or ""),
            "national_code": str(getattr(profile, "national_code", "") or ""),
            "mobile": str(getattr(user, "mobile", "") or ""),
        },
        "today": today,
    }
