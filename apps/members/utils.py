import re

from django.core.exceptions import ValidationError
from django.db.models import Q


DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def normalize_national_code(value):
    if value is None:
        return None

    value = str(value).translate(DIGIT_TRANSLATION).strip()
    return value or None


def validate_national_code(value):
    if not value:
        return

    value = normalize_national_code(value)

    if not re.fullmatch(r"\d{10}", value):
        raise ValidationError("کد ملی باید دقیقاً ۱۰ رقم باشد.")

    if len(set(value)) == 1:
        raise ValidationError("کد ملی واردشده معتبر نیست.")

    checksum = sum(
        int(value[index]) * (10 - index)
        for index in range(9)
    )
    remainder = checksum % 11
    expected_digit = remainder if remainder < 2 else 11 - remainder

    if int(value[9]) != expected_digit:
        raise ValidationError("کد ملی واردشده معتبر نیست.")


CASE_NUMBER_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def normalize_case_number(value):
    """Normalize whitespace and Persian/Arabic digits in a member file number."""
    if value is None:
        return None
    value = re.sub(r"\s+", "", str(value).translate(CASE_NUMBER_DIGITS)).strip()
    return value or None


def normalize_member_search_query(value):
    """Normalize a member search term while preserving its searchable text.

    Persian and Arabic-Indic digits are converted to ASCII digits and repeated
    whitespace is collapsed. Other characters and separators are preserved.
    """
    if value is None:
        return ""

    value = str(value).translate(DIGIT_TRANSLATION)
    return re.sub(r"\s+", " ", value).strip()


def member_profile_search_q(value, *, prefix=""):
    """Build a Q expression for searching member identifiers.

    ``prefix`` is a Django relation path ending at MemberProfile, for example
    ``recipient_user__member_profile__`` when searching a Delivery queryset.
    The official license/file number is canonical. Legacy columns remain
    in the query temporarily so older rows are not hidden during rollout.
    """
    query = normalize_member_search_query(value)
    if not query:
        return Q()

    case_query = normalize_case_number(query)

    return (
        Q(**{f"{prefix}national_code__icontains": query})
        | Q(**{f"{prefix}license_number__icontains": case_query})
    )
