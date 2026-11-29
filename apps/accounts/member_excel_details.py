
from __future__ import annotations

from django.core.exceptions import ValidationError

from apps.secretariat.jalali_forms import JalaliDateField

from .member_import import (
    NATIONAL_CODE_HEADER_NAMES,
    clean_cell_text,
    normalize_header,
    normalize_national_code,
)


PROFILE_IMPORT_FIELDS = (
    "previous_first_name",
    "previous_last_name",
    "father_name",
    "english_first_name",
    "english_last_name",
    "birth_date",
    "birth_place_province",
    "birth_place_city",
    "id_issue_province",
    "id_issue_city",
    "marital_status",
    "membership_status",
    "membership_date",
    "notes",
    "office_phone",
    "office_address",
    "postal_code",
    "home_phone",
    "home_address",
    "home_postal_code",
    "origin_bar_name",
    "support_fund_code",
    "practice_areas",
)

EDUCATION_FIELDS = (
    "degree_group",
    "degree_level",
    "field_of_study",
    "university_name",
    "graduation_date",
    "graduation_year",
    "notes",
)

TRANSFER_FIELDS = (
    "source_bar",
    "source_province",
    "source_city",
    "destination_bar",
    "destination_province",
    "destination_city",
    "transfer_date",
    "decision_number",
    "decision_date",
    "notes",
)

EDUCATION_KEY_FIELDS = (
    "degree_group",
    "degree_level",
    "field_of_study",
    "university_name",
    "graduation_date",
    "graduation_year",
)

TRANSFER_KEY_FIELDS = (
    "source_bar",
    "source_province",
    "source_city",
    "destination_bar",
    "destination_province",
    "destination_city",
    "transfer_date",
    "decision_number",
    "decision_date",
)


def _is_empty(value):
    return value is None or (
        isinstance(value, str) and not value.strip()
    )


def _clean_model_field(field, raw_value):
    if _is_empty(raw_value):
        return None

    if field.get_internal_type() == "DateField":
        return JalaliDateField(required=False).clean(raw_value)

    # Accept either stored choice values or their displayed labels.
    if field.choices:
        normalized = normalize_header(raw_value)

        for choice_value, choice_label in field.flatchoices:
            if (
                normalized == normalize_header(choice_value)
                or normalized == normalize_header(choice_label)
            ):
                raw_value = choice_value
                break

    return field.clean(raw_value, None)


def _column_index(headers, aliases):
    accepted = {
        normalize_header(alias)
        for alias in aliases
        if alias is not None
    }

    for index, header in enumerate(headers):
        if normalize_header(header) in accepted:
            return index

    return None



def _field_indexes(headers, model, field_names):
    result = {}

    header_aliases = {
        "source_bar": (
            "source_bar_name",
            "origin_bar_name",
            "origin_bar",
            "نام کانون مبدأ",
            "نام کانون مبدا",
            "کانون مبدأ",
            "کانون مبدا",
        ),
        "destination_bar": (
            "destination_bar_name",
            "target_bar_name",
            "target_bar",
            "نام کانون مقصد",
            "کانون مقصد",
        ),
    }

    for name in field_names:
        try:
            field = model._meta.get_field(name)
        except Exception:
            continue

        accepted_names = [
            field.name,
            str(field.verbose_name),
            *header_aliases.get(name, ()),
        ]

        index = _column_index(headers, accepted_names)

        if index is not None:
            result[name] = index

    return result



def extract_profile_data(headers, row, profile_model):
    """
    Read optional MemberProfile fields from the Members sheet.

    Returns (cleaned_values, errors).
    Empty Excel cells are ignored.
    """

    indexes = _field_indexes(
        headers,
        profile_model,
        PROFILE_IMPORT_FIELDS,
    )

    cleaned_values = {}
    errors = []

    for field_name, index in indexes.items():
        raw_value = row[index] if index < len(row) else None

        if _is_empty(raw_value):
            continue

        field = profile_model._meta.get_field(field_name)

        try:
            cleaned_values[field_name] = _clean_model_field(
                field,
                raw_value,
            )
        except (ValidationError, ValueError, TypeError) as exc:
            errors.append(
                f"ستون «{field.verbose_name}»: {exc}"
            )

    return cleaned_values, errors


def _find_sheet(workbook, aliases, excluded_sheet=None):
    accepted = {
        normalize_header(name.replace("\u200c", ""))
        for name in aliases
    }

    for name in workbook.sheetnames:
        if name == excluded_sheet:
            continue

        normalized = normalize_header(name.replace("\u200c", ""))

        if normalized in accepted:
            return workbook[name]

    return None


def _related_issue(sheet_name, source_row, reason, member=None):
    issue = {
        "row_number": (
            member.row_number if member is not None else -source_row
        ),
        "category": "incomplete",
        "category_label": "اطلاعات ناقص",
        "mobile": member.mobile if member is not None else "",
        "national_code": (
            member.national_code if member is not None else ""
        ),
        "membership_number": (
            member.membership_number if member is not None else ""
        ),
        "case_number": member.case_number if member is not None else "",
        "reason": f"شیت {sheet_name}، ردیف {source_row}: {reason}",
        "source_sheet": sheet_name,
        "source_row_number": source_row,
    }
    return issue


def _attach_related_sheet(
    workbook,
    *,
    sheet_aliases,
    display_name,
    profile_model,
    records,
    relation_name,
    field_names,
    key_fields,
    collection_name,
    excluded_sheet,
):
    worksheet = _find_sheet(
        workbook,
        sheet_aliases,
        excluded_sheet=excluded_sheet,
    )

    if worksheet is None:
        return []

    iterator = worksheet.iter_rows(values_only=True)
    issues = []

    try:
        try:
            headers = list(next(iterator))
        except StopIteration:
            return [
                _related_issue(
                    display_name,
                    1,
                    "شیت خالی است.",
                )
            ]

        national_code_index = _column_index(
            headers,
            set(NATIONAL_CODE_HEADER_NAMES)
            | {
                "national_code",
                "nationalcode",
                "member_national_code",
                "کد ملی",
                "کدملی",
            },
        )

        if national_code_index is None:
            return [
                _related_issue(
                    display_name,
                    1,
                    "ستون کد ملی پیدا نشد.",
                )
            ]

        indexes = _field_indexes(
            headers,
            profile_model._meta.get_field(relation_name).related_model,
            field_names,
        )

        records_by_code = {
            record.national_code: record
            for record in records
            if record.national_code
        }

        seen_signatures = set()

        for source_row, row in enumerate(iterator, start=2):
            values = list(row)

            if all(_is_empty(value) for value in values):
                continue

            raw_code = (
                values[national_code_index]
                if national_code_index < len(values)
                else None
            )

            try:
                national_code = normalize_national_code(raw_code)
            except (ValueError, TypeError) as exc:
                issues.append(
                    _related_issue(
                        display_name,
                        source_row,
                        f"کد ملی معتبر نیست: {exc}",
                    )
                )
                continue

            member = records_by_code.get(national_code)

            if member is None:
                issues.append(
                    _related_issue(
                        display_name,
                        source_row,
                        "هیچ عضو معتبری با این کد ملی در شیت Members پیدا نشد.",
                    )
                )
                continue

            payload = {}
            row_errors = []

            for field_name, index in indexes.items():
                raw_value = values[index] if index < len(values) else None

                if _is_empty(raw_value):
                    continue

                model = profile_model._meta.get_field(
                    relation_name
                ).related_model
                field = model._meta.get_field(field_name)

                try:
                    payload[field_name] = _clean_model_field(
                        field,
                        raw_value,
                    )
                except (ValidationError, ValueError, TypeError) as exc:
                    row_errors.append(
                        f"{field.verbose_name}: {exc}"
                    )

            if row_errors:
                issues.append(
                    _related_issue(
                        display_name,
                        source_row,
                        "؛ ".join(row_errors),
                        member,
                    )
                )
                continue

            if not payload:
                continue

            signature = (
                national_code,
                *(
                    payload.get(name)
                    for name in key_fields
                ),
            )

            if all(
                value in (None, "")
                for value in signature[1:]
            ):
                issues.append(
                    _related_issue(
                        display_name,
                        source_row,
                        "اطلاعات اصلی این سابقه خالی است.",
                        member,
                    )
                )
                continue

            if signature in seen_signatures:
                issues.append(
                    _related_issue(
                        display_name,
                        source_row,
                        "این سابقه در همین فایل اکسل تکراری است.",
                        member,
                    )
                )
                continue

            seen_signatures.add(signature)

            getattr(member, collection_name).append(payload)

    finally:
        close_iterator = getattr(iterator, "close", None)
        if callable(close_iterator):
            close_iterator()

    return issues


def attach_related_sheets(
    workbook,
    records,
    profile_model,
    *,
    primary_sheet_name,
):
    """Attach Educations and Transfers rows to their member records."""

    issues = []

    try:
        profile_model._meta.get_field("educations")
        profile_model._meta.get_field("transfers")
    except Exception:
        return issues

    issues.extend(
        _attach_related_sheet(
            workbook,
            sheet_aliases=(
                "Educations",
                "Education",
                "تحصیلات",
                "سوابق تحصیلی",
            ),
            display_name="Educations",
            profile_model=profile_model,
            records=records,
            relation_name="educations",
            field_names=EDUCATION_FIELDS,
            key_fields=EDUCATION_KEY_FIELDS,
            collection_name="educations",
            excluded_sheet=primary_sheet_name,
        )
    )

    issues.extend(
        _attach_related_sheet(
            workbook,
            sheet_aliases=(
                "Transfers",
                "Transfer",
                "انتقالات",
                "سوابق انتقال",
            ),
            display_name="Transfers",
            profile_model=profile_model,
            records=records,
            relation_name="transfers",
            field_names=TRANSFER_FIELDS,
            key_fields=TRANSFER_KEY_FIELDS,
            collection_name="transfers",
            excluded_sheet=primary_sheet_name,
        )
    )

    return issues




def create_missing_related_rows(profile, record):
    """
    Create only missing education/transfer history rows.
    Existing history is never deleted or overwritten.
    """

    definitions = (
        ("educations", record.educations, EDUCATION_KEY_FIELDS),
        ("transfers", record.transfers, TRANSFER_KEY_FIELDS),
    )

    for relation_name, rows, key_fields in definitions:
        if not rows:
            continue

        manager = getattr(profile, relation_name)
        model = manager.model

        for payload in rows:
            lookup = {}

            for field_name in key_fields:
                field = model._meta.get_field(field_name)
                value = payload.get(field_name)

                if value is None and field.empty_strings_allowed:
                    value = ""

                lookup[field_name] = value

            if manager.filter(**lookup).exists():
                continue

            instance = model(
                member_profile=profile,
                **payload,
            )
            instance.full_clean()
            instance.save()
