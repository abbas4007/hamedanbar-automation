import re
import unicodedata

from django.core.exceptions import ValidationError


_MOBILE_SEPARATORS_RE = re.compile(r"[\s().\-]")
_IRAN_MOBILE_RE = re.compile(r"09\d{9}\Z")


def normalize_mobile(value):
    """Normalize an Iranian mobile number to 09123456789 format."""
    if value is None:
        return None

    value = str(value).strip()
    if not value:
        return None

    converted = []
    for char in value:
        try:
            converted.append(str(unicodedata.decimal(char)))
        except (TypeError, ValueError):
            converted.append(char)

    digits = _MOBILE_SEPARATORS_RE.sub("", "".join(converted))

    if digits.startswith("+98"):
        digits = "0" + digits[3:]
    elif digits.startswith("0098"):
        digits = "0" + digits[4:]
    elif digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "0" + digits

    if not _IRAN_MOBILE_RE.fullmatch(digits):
        raise ValidationError(
            "شماره موبایل معتبر نیست. شماره باید متعلق به ایران و ۱۱ رقمی باشد.",
            code="invalid_mobile",
        )

    return digits


def validate_mobile(value):
    """Django validator. It checks the value but does not replace it."""
    if value in (None, ""):
        return
    normalize_mobile(value)
