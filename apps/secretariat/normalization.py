"""Canonicalization helpers for Persian and Latin registry identifiers."""
from __future__ import annotations

import unicodedata


_DIGIT_TRANSLATION = str.maketrans(
    {
        **{chr(ord("۰") + index): str(index) for index in range(10)},
        **{chr(ord("٠") + index): str(index) for index in range(10)},
    }
)

_SEPARATOR_TRANSLATION = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ـ": "",
        "／": "/",
        "⁄": "/",
        "∕": "/",
        "－": "-",
        "–": "-",
        "—": "-",
    }
)


def clean_registration_number_display(value: object) -> str:
    """Clean unsafe invisible controls while preserving visible user formatting."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).strip()
    return "".join(
        char
        for char in text
        if unicodedata.category(char) not in {"Cf", "Cc", "Cs"}
    )


def normalize_registration_number(value: object) -> str:
    """Return a stable comparison/storage key without changing display digits.

    Persian and Arabic-Indic digits map to ASCII; whitespace and invisible
    formatting characters are removed; common Arabic letter variants and
    separator variants are unified; Latin letters are upper-cased.
    """
    text = clean_registration_number_display(value)
    text = text.translate(_DIGIT_TRANSLATION).translate(_SEPARATOR_TRANSLATION)
    text = "".join(char for char in text if not char.isspace())
    return text.upper()
